"""Turning Claude Code log entries into paper. No printer needed."""
import json

import pytest
from escpos.printer import Dummy

import follow
import printer


def text(lines):
    return "\n".join("".join(t for t, _ in runs) for _, runs in lines)


def assistant(*blocks, **message):
    return {"type": "assistant", "message": {"content": list(blocks), **message}}


def user(content, **extra):
    return {"type": "user", "message": {"content": content}, **extra}


SAMPLE = """## A **heading**
Some **bold words that are long enough to wrap onto the next line** and `code` \u2014 \U0001f600 done.

- item with [a link](https://example.com) and more words so that it wraps
  1. nested

| Name | Value |
|---|---|
| one | two |

```
x = 1  # """ + "y" * 100 + "\n```"


def test_nothing_is_wider_than_the_paper():
    for font, runs in follow.markdown(SAMPLE):
        assert sum(len(t) for t, _ in runs) <= (follow.WIDE if font == "a" else follow.SMALL)


def test_markdown_symbols_are_removed_and_content_kept():
    out = text(follow.markdown(SAMPLE))
    for gone in ("**", "##", "`", "](", "|", "\U0001f600"):
        assert gone not in out
    for kept in ("A heading", "a link", "one - two", "x = 1"):
        assert kept in out


def test_bold_survives_wrapping():
    lines = follow.wrap([("aa ", False), ("bb cc", True), (" dd", False)], 5)
    assert lines == [[("aa ", False), ("bb", True)], [("cc", True), (" dd", False)]]


def test_snake_case_and_globs_are_untouched():
    assert follow.inline("a_b_c 2*3*4 `*.py`") == [("a_b_c 2*3*4 ", False), ("*.py", False)]


def test_control_codes_cannot_reach_the_printer():
    assert follow.printable("a\x1b\x1dV\x00b") == "aVb"


def test_maths_signs_never_vanish():
    assert follow.printable("25/3 \u2248 8.33") == "25/3 ~ 8.33"
    assert follow.printable("a \u2208 b \u591c \U0001f600") == "a ? b ? "


def test_accents_print_without_question_marks():
    d = Dummy(profile=printer.PROFILE)
    follow.write(d, follow.markdown("\u00e9 \u00f1 \u00fc \u20ac \u201cq\u201d \u2192"))
    assert b"?" not in d.output


def test_user_message_is_shown_but_injected_text_is_not():
    assert "hello" in text(follow.render(user("hello")))
    assert follow.render(user("secret", isMeta=True)) == []
    assert follow.render(user("<command-name>/clear</command-name>")) == []
    assert "hidden" not in text(follow.render(user("hi <system-reminder>hidden</system-reminder>")))


def test_thinking_is_printed_only_when_it_has_text():
    assert follow.render(assistant({"type": "thinking", "thinking": ""})) == []
    assert "hmm" in text(follow.render(assistant({"type": "thinking", "thinking": "hmm"})))


def test_tool_commands_and_results_are_not_printed():
    call = {"type": "tool_use", "name": "Bash", "input": {"command": "TOKEN=abc x"}}
    out = text(follow.render(assistant(call)))
    assert "Bash" in out and "abc" not in out
    result = {"type": "tool_result", "content": "password", "is_error": True}
    assert text(follow.render(user([result]))) == "  failed"


def test_long_output_is_capped():
    out = follow.render(assistant({"type": "text", "text": "word\n" * 500}))
    assert len(out) < 130 and "more lines" in text(out)


def test_cut_only_after_a_finished_reply():
    block = {"type": "text", "text": "x"}
    assert follow.render(assistant(block, stop_reason="end_turn"), cut=True)[-1] == follow.CUT
    assert follow.CUT not in follow.render(assistant(block, stop_reason="tool_use"), cut=True)
    assert follow.CUT not in follow.render(assistant(block, stop_reason="end_turn"))


def test_half_written_log_lines_wait(tmp_path):
    path = tmp_path / "s.jsonl"
    line = json.dumps(user("hi"))
    path.write_text(line[:10])
    log = follow.Log(path)
    assert log.read() == []
    with path.open("a") as f:
        f.write(line[10:] + "\n")
    assert log.read() == [user("hi")]


def test_last_exchange_starts_at_the_prompt():
    log = [user("one"), assistant(), user("two"), user([{"type": "tool_result"}]), assistant()]
    assert follow.last_exchanges(log, 1) == log[2:]
    assert follow.last_exchanges(log, 9) == log
    assert follow.last_exchanges(log, 0) == []


def test_printer_trouble_is_waited_out(monkeypatch):
    monkeypatch.setattr(follow.time, "sleep", lambda s: None)
    calls = []

    def flaky(lines):
        calls.append(lines)
        if len(calls) < 3:
            raise printer.PrinterError("off")

    follow.send(["x"], flaky)
    assert calls == [["x"]] * 3


def test_giving_up_when_the_session_is_over():
    def broken(lines):
        raise printer.PrinterError("off")
    follow.send(["x"], broken, lambda: True)  # returns instead of looping


def test_pointer_follows_session_changes(tmp_path):
    def add(path, words):
        with path.open("a") as f:
            f.write(json.dumps(user(words)) + "\n")

    def point(path, size):
        pointer.write_text(json.dumps({"path": str(path), "size": size}))

    first, second, pointer = (tmp_path / n for n in ("1.jsonl", "2.jsonl", "p"))
    pointer.touch()
    source = follow.Pointed(pointer)
    assert source.read() == []
    point(first, 0)
    assert source.read() == []  # log not created yet
    add(first, "a")
    assert source.read() == [user("a")]
    add(second, "old")
    point(second, second.stat().st_size)
    add(first, "b")
    add(second, "new")
    assert source.read() == [user("b"), user("new")]  # tail of one, start of the next
    pointer.unlink()
    add(second, "last")
    assert source.ended() and source.read() == [user("last")]


# --- streaming ---

LONG = SAMPLE + "\n\n```\n" + "code\n" * 30 + "```\nafter\n" + "word\n" * 200


@pytest.fixture
def live(tmp_path):
    path = tmp_path / "stream"
    path.touch()
    live = follow.Live(path)

    def feed(delta, final=False, key="m"):
        with path.open("a") as f:
            f.write(json.dumps({"message_id": key, "delta": delta, "final": final}) + "\n\n")
        return live.read()
    live.feed = feed
    return live


@pytest.mark.parametrize("sample", [SAMPLE, LONG])
def test_streaming_line_by_line_prints_the_same_as_all_at_once(live, sample):
    lines = [x for s in sample.splitlines(keepends=True) for x in live.feed(s)]
    lines += live.feed("", final=True)
    assert lines == follow.reply(sample)
    assert live.logged(sample) == []  # and the log doesn't print it again


def test_the_log_completes_an_unfinished_stream(live):
    lines = live.feed("one\n") + live.logged("one\ntwo")
    assert lines == follow.reply("one\ntwo")
    assert live.feed("two", final=True) == []


def test_a_reply_logged_before_it_streams_prints_once(live):
    assert live.logged("one\ntwo") == follow.reply("one\ntwo")
    assert live.feed("one\n") == live.feed("two", final=True) == []
    assert live.feed("one", final=True, key="next") == follow.reply("one")


def test_a_streamed_reply_is_still_cut(live):
    live.feed("x", final=True)
    entry = assistant({"type": "text", "text": "x"}, stop_reason="end_turn")
    assert follow.render(entry, True, live.logged) == [follow.CUT]


# --- pacing ---

def test_a_burst_is_spread_out_but_a_backlog_speeds_up():
    assert follow.pace(1) == follow.pace(5) == follow.LINE_SECONDS
    assert follow.pace(100) < follow.pace(20) < follow.LINE_SECONDS


def test_lines_go_out_singly_and_the_rest_flush_at_the_end(tmp_path, monkeypatch):
    log, pointer = tmp_path / "log", tmp_path / "p"
    log.write_text(json.dumps(user("a\nb\nc\nd")) + "\n")
    pointer.write_text(json.dumps({"path": str(log), "size": 0}))
    (tmp_path / "stream").touch()
    monkeypatch.setattr(follow, "LINE_SECONDS", 0)
    sent = []

    def output(lines):
        sent.append(lines)
        if len(sent) == 3:
            pointer.unlink()

    follow.follow_pointer(pointer, output, False)
    assert [len(x) for x in sent] == [1, 1, 1, 3]
    assert [x for xs in sent for x in xs] == follow.render(user("a\nb\nc\nd"))


def test_paper_stays_open_and_reconnects_after_trouble(tmp_path, monkeypatch):
    opened = []

    class Fake(Dummy):
        def close(self):
            pass

    def open_usb():
        opened.append(Fake(profile=printer.PROFILE))
        return opened[-1]

    ok = printer.Status(True, False, False, False, False)
    out = printer.Status(True, False, False, False, True)
    state = [ok]
    monkeypatch.setattr(follow.tempfile, "gettempdir", lambda: str(tmp_path))
    monkeypatch.setattr(printer, "open_usb", open_usb)
    monkeypatch.setattr(printer, "status", lambda p: state[0])
    monkeypatch.setattr(printer, "wait_until_done", lambda p, timeout: None)
    paper, line = follow.Paper(), [("a", [("x", False)])]
    paper(line), paper(line)
    assert len(opened) == 1
    state[0] = out
    with pytest.raises(printer.PrinterError):
        paper(line)
    state[0] = ok
    paper(line)
    assert len(opened) == 2
    paper.close()
