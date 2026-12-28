#!/usr/bin/env python3
"""Print a Claude Code conversation as it happens.

The easy way is `claude-print`, which runs claude and this together. By hand,
start `claude` in one terminal, then run this in another:

  follow.py               print new entries from the most recently active session
  follow.py --last 1      first catch up on the last exchange, then follow
  follow.py --last 1 --once    print the last exchange and stop
  follow.py --preview     show on screen instead of paper
  follow.py --cut         cut the paper after each finished reply
"""
import argparse
import fcntl
import json
import re
import sys
import tempfile
import textwrap
import time
import unicodedata
from pathlib import Path

import printer

LOGS = Path.home() / ".claude" / "projects"
WIDE, SMALL = printer.COLUMNS, 56  # characters per line in fonts A and B
MAX_LINES = {"you": 30, "thinking": 40, "reply": 120, "code": 15}
RETRY_SECONDS = 5
LINE_SECONDS = 0.25   # slowest pace while streaming, per line
CATCH_UP_SECONDS = 2.5  # go faster if the backlog would take longer than this
IDLE_SECONDS = 3      # then let other programs use the printer

# A printable line is (font, [(text, bold), ...]). CUT is a line on its own.
CUT = ("cut", [])


# --- text ------------------------------------------------------------------

REPLACE = str.maketrans({
    "\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"', "\u2013": "-", "\u2014": "-",
    "\u2212": "-", "\u2026": "...", "\u2022": "-", "\u2192": "->", "\u2190": "<-", "\u2713": "yes",
    "\u2705": "yes", "\u274c": "no", "\u2264": "<=", "\u2265": ">=", "\u2248": "~", "\u2260": "!=", "\u00a0": " ", "\t": "    "})


def printable(text):
    """Swap typographic characters for simple ones; drop what the fonts lack."""
    out = []
    for c in text.translate(REPLACE):
        if c == "\n" or " " <= c <= "~":
            out.append(c)
        elif unicodedata.category(c)[0] == "C":  # never pass control codes on
            continue
        else:
            try:
                c.encode("cp858")
                out.append(c)
            except UnicodeEncodeError:
                plain = unicodedata.normalize("NFKD", c).encode("ascii", "ignore").decode()
                # Emoji and accents may vanish; a lost letter or maths sign must show.
                lost = unicodedata.category(c)[0] in "LN" or unicodedata.category(c) == "Sm"
                out.append(plain or ("?" if lost else ""))
    return "".join(out)


def inline(text):
    """Split Markdown into (text, bold) runs, removing links and backticks."""
    text = re.sub(r"!?\[([^\]]+)\]\([^)]+\)", r"\1", text)
    runs = []
    for i, part in enumerate(re.split(r"\*\*(.+?)\*\*", text)):
        for j, piece in enumerate(re.split(r"`([^`]+)`", part)):
            if j % 2 == 0:  # outside code, *emphasis* marks go too
                piece = re.sub(r"(?<![\w*])\*([^*\s][^*]*)\*(?![\w*])", r"\1", piece)
            if piece:
                runs.append((piece, i % 2 == 1))
    return runs


def wrap(runs, width, first="", rest=""):
    """Word-wrap (text, bold) runs, keeping bold on the right characters."""
    plain = "".join(t for t, _ in runs)
    bold = [b for t, b in runs for _ in t]
    lines, pos = [], 0
    for n, line in enumerate(textwrap.wrap(
            plain, width - max(len(first), len(rest)), break_on_hyphens=False)):
        out = [(first if n == 0 else rest, False)]
        for c in line:
            while plain[pos] != c:  # skip whitespace that wrapping swallowed
                pos += 1
            if out[-1][1] == bold[pos]:
                out[-1] = (out[-1][0] + c, out[-1][1])
            else:
                out.append((c, bold[pos]))
            pos += 1
        lines.append([r for r in out if r[0]])
    return lines


def cap(lines, limit):
    if len(lines) <= limit:
        return lines
    return lines[:limit] + [("b", [(f"[... {len(lines) - limit} more lines]", False)])]


def markdown(text, done=True):
    """Render Markdown. Until done, what is returned only ever gets longer."""
    if not done:  # a batch's last newline doesn't start an empty line yet
        text = text.removesuffix("\n")
    lines, code = [], None
    for raw in printable(text).split("\n"):
        if raw.lstrip().startswith("```"):
            if code is not None:
                lines += cap(code, MAX_LINES["code"])
            code = [] if code is None else None
            continue
        if code is not None:
            code += [("b", [("  " + s, False)]) for s in textwrap.wrap(
                raw, SMALL - 2, drop_whitespace=False) or [""]]
            continue
        s = raw.strip()
        if not s:
            if lines and lines[-1][1]:
                lines.append(("a", []))
        elif re.fullmatch(r"[-*_]{3,}", s):
            lines.append(("a", [("-" * WIDE, False)]))
        elif re.fullmatch(r"\|?[\s:|-]+\|?", s) and "-" in s and "|" in s:
            continue  # the rule under a table heading
        elif m := re.match(r"#+\s+(.*)", s):
            lines += [("a", w) for w in wrap([(m[1].replace("**", ""), True)], WIDE)]
        elif s.startswith("|"):
            cells = [c.strip() for c in s.strip("|").split("|")]
            row = " - ".join([f"**{cells[0]}**" if cells[0] and "**" not in cells[0]
                              else cells[0]] + [c for c in cells[1:] if c])
            lines += [("a", w) for w in wrap(inline(row), WIDE, "", "  ")]
        elif m := re.match(r"([-*+]|\d+[.)])\s+(.*)", s):
            pad = " " * min(len(raw) - len(raw.lstrip()), 6)
            mark = pad + ("-" if m[1] in "-*+" else m[1]) + " "
            lines += [("a", w) for w in wrap(inline(m[2]), WIDE, mark, " " * len(mark))]
        else:
            lines += [("a", w) for w in wrap(inline(s.lstrip("> ")), WIDE)]
    if code:
        lines += cap(code, MAX_LINES["code"]) if done else code[:MAX_LINES["code"]]
    while lines and not lines[-1][1]:
        lines.pop()
    return lines


# --- conversation ----------------------------------------------------------

def header(title, fill="-"):
    return ("a", [(f"{fill * 2} {title} ".ljust(WIDE, fill), True)])


def tool_line(block):
    """Name a tool call without printing commands, which can hold secrets."""
    args = block.get("input") or {}
    detail = args.get("description") or args.get("query") or args.get("skill") or ""
    if not detail and args.get("file_path"):
        detail = Path(args["file_path"]).name
    if not detail and args.get("url"):
        detail = re.sub(r"^https?://([^/?#]+).*", r"\1", args["url"])
    text = " ".join(printable(f"{block['name']}: {detail}" if detail else block["name"]).split())
    return ("b", [("> " + textwrap.shorten(text, SMALL - 2, placeholder="..."), False)])


def is_prompt(entry):
    return bool(entry.get("type") == "user" and user_text(entry))


def user_text(entry):
    """What the person typed, or '' for tool results and injected text."""
    if entry.get("isMeta") or entry.get("isSidechain") or entry.get("isCompactSummary"):
        return ""
    content = entry["message"]["content"]
    if not isinstance(content, str):
        content = "\n".join(b["text"] for b in content if b.get("type") == "text")
    content = re.sub(r"<system-reminder>.*?</system-reminder>", "", content, flags=re.S).strip()
    return "" if re.match(r"<(command-|local-command|task-notification)", content) else content


def reply(text, done=True):
    body, limit = markdown(text, done), MAX_LINES["reply"]
    return [("a", []), header("CLAUDE"), *(cap(body, limit) if done else body[:limit])]


def render(entry, cut=False, reply=reply):
    """Turn one log entry into printable lines."""
    if entry.get("type") not in ("user", "assistant") or entry.get("isSidechain"):
        return []
    blank, message = ("a", []), entry["message"]
    if text := user_text(entry) if entry["type"] == "user" else "":
        body = [("a", [(s, True)]) for para in printable(text).split("\n")
                for s in textwrap.wrap(para, WIDE) or [""]]
        return [blank, header("YOU", "="), *cap(body, MAX_LINES["you"])]
    lines = []
    for b in message["content"] if isinstance(message["content"], list) else []:
        kind = b.get("type")
        if kind == "thinking" and b["thinking"].strip():
            body = [("b", [("  " + s, False)]) for para in printable(b["thinking"]).split("\n")
                    for s in textwrap.wrap(para.replace("**", ""), SMALL - 2)]
            lines += [blank, ("b", [("~ thinking", True)]), *cap(body, MAX_LINES["thinking"])]
        elif kind == "text" and entry["type"] == "assistant" and b["text"].strip():
            lines += reply(b["text"])
        elif kind == "tool_use":
            lines.append(tool_line(b))
        elif kind == "tool_result":
            lines.append(("b", [("  failed" if b.get("is_error") else "  ok", False)]))
    if cut and entry["type"] == "assistant" and message.get("stop_reason") == "end_turn" \
            and any(b.get("type") == "text" for b in message["content"]):
        lines.append(CUT)
    return lines


# --- output ----------------------------------------------------------------

def to_screen(lines):
    for font, runs in lines:
        if font == "cut":
            print("- - - cut - - -")
        else:
            print("".join(f"\033[1m{t}\033[0m" if bold else t for t, bold in runs), flush=True)


def write(p, lines):
    for font, runs in lines:
        if font == "cut":
            p.cut()
            continue
        for text, bold in runs:
            p.set(font=font, bold=bold)
            p.text(text)
        p._raw(b"\n")
    p.set(font="a", bold=False)


class Paper:
    """Prints lines, staying connected between calls because opening is slow."""

    def __init__(self):
        self.p = self.lock = None

    def __call__(self, lines):
        try:
            if not self.p:
                # Opening resets the printer, so a second follower must wait its turn.
                self.lock = open(Path(tempfile.gettempdir()) / "pos-printer.lock", "a")
                fcntl.flock(self.lock, fcntl.LOCK_EX)
                self.p = printer.open_usb()
                self.check()
                self.p.hw("INIT")
            else:
                self.check()
            write(self.p, lines)
            printer.wait_until_done(self.p, timeout=60)
            print(f"Printed {len(lines)} lines", file=sys.stderr, flush=True)
        except BaseException:
            self.close()
            raise

    def check(self):
        s = printer.status(self.p)
        if not s.online or s.paper_out:
            raise printer.PrinterError(f"Printer not ready: {s}")

    def close(self):
        p, lock, self.p, self.lock = self.p, self.lock, None, None
        try:
            if p:
                p.close()
        finally:
            if lock:
                lock.close()


def to_paper(lines):
    paper = Paper()
    try:
        paper(lines)
    finally:
        paper.close()


def pace(backlog):
    """Seconds to give the next line, so bursts come out evenly but don't lag."""
    return min(LINE_SECONDS, CATCH_UP_SECONDS / max(backlog, 1))


def send(lines, output, stopping=lambda: False):
    """Output lines, waiting out printer trouble so nothing is lost."""
    complained = None
    while True:
        try:
            return output(lines)
        except Exception as e:  # printer off, unplugged, out of paper...
            if str(e) != complained:
                complained = str(e)
                print(f"Waiting for printer: {e}", file=sys.stderr, flush=True)
            if stopping():
                print(f"Gave up on {len(lines)} lines", file=sys.stderr, flush=True)
                return
            time.sleep(RETRY_SECONDS)


# --- following -------------------------------------------------------------

class Log:
    """Reads complete lines from a growing file."""

    def __init__(self, path, start=0):
        self.file, self.partial = open(path, "rb"), b""
        self.file.seek(start)

    def read(self):
        *done, self.partial = (self.partial + self.file.read()).split(b"\n")
        entries = []
        for line in done:
            try:
                entries.append(json.loads(line))
            except ValueError:
                pass
        return entries


class Pointed:
    """Reads whichever log a pointer file names, for claude-print.

    The pointer holds the log's path and its size when the session started, so
    resumed conversations aren't reprinted. Deleting it means the session is over.
    """

    def __init__(self, pointer):
        self.pointer, self.target, self.log = pointer, None, None

    def ended(self):
        return not self.pointer.exists()

    def read(self):
        entries = self.log.read() if self.log else []
        try:
            target = json.loads(self.pointer.read_text() or "null")
        except FileNotFoundError:
            return entries
        if target and target != self.target:
            try:
                self.log = Log(target["path"], target["size"])
            except FileNotFoundError:  # created with the first message
                return entries
            self.target = target
            entries += self.log.read()
        return entries


class Live:
    """Replies as they stream, from the MessageDisplay hook in claude-print.

    The log gets each reply only once it is complete. It then finishes off
    whatever the stream has not printed, so a missed batch loses nothing.
    """

    def __init__(self, path):
        self.log = Log(path)
        self.open = {}      # message id -> [text so far, lines printed, finished]
        self.closed = set()  # ids the log has finished off
        self.early = []     # replies the log delivered before the stream did

    def read(self):
        lines = []
        for e in self.log.read():
            key = e["message_id"]
            if key in self.closed or e.get("agent_id"):
                continue
            state = self.open.setdefault(key, ["", 0, False])
            state[0] += e["delta"]
            state[2] = e["final"]
            text = state[0].strip()
            if not text:
                continue
            if not state[1]:
                match = next((t for t in self.early if t.startswith(text)), None)
                if match is not None:
                    self.early.remove(match)
                    self.close(key)
                    continue
            lines += self.advance(state, state[0], state[2])
        return lines

    def advance(self, state, text, done):
        lines = reply(text, done)
        new, state[1] = lines[state[1]:], max(state[1], len(lines))
        return new

    def close(self, key):
        del self.open[key]
        self.closed.add(key)

    def logged(self, text):
        """Lines still to print for a complete reply found in the log."""
        for key, state in reversed(self.open.items()):
            if state[1] and text.strip().startswith(state[0].strip()):
                self.close(key)
                return [] if state[2] else self.advance(state, text, True)
        self.early = [*self.early[-7:], text.strip()]
        return reply(text)


def follow_pointer(pointer, output, cut):
    source, live = Pointed(pointer), Live(pointer.with_name("stream"))
    queue, last = [], time.monotonic()
    try:
        while True:
            started = time.monotonic()
            ended = source.ended()  # checked first, so the last read misses nothing
            queue += [line for e in source.read() for line in render(e, cut, live.logged)]
            queue += live.read()
            if ended:
                if queue:
                    send(queue, output, source.ended)
                return
            wait = 0.05
            if queue:
                wait = pace(len(queue))
                send([queue.pop(0)], output, source.ended)
                last = time.monotonic()
            elif time.monotonic() - last > IDLE_SECONDS and isinstance(output, Paper):
                output.close()
            time.sleep(max(0, started + wait - time.monotonic()))
    finally:
        if isinstance(output, Paper):
            output.close()


def newest_session():
    logs = [p for p in LOGS.glob("*/*.jsonl") if p.is_file()]
    if not logs:
        sys.exit(f"No Claude Code sessions found in {LOGS}")
    return max(logs, key=lambda p: p.stat().st_mtime)


def last_exchanges(entries, count):
    prompts = [i for i, e in enumerate(entries) if is_prompt(e)]
    return entries[prompts[-min(count, len(prompts))]:] if count and prompts else []


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--last", type=int, default=0, metavar="N")
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--preview", action="store_true")
    ap.add_argument("--cut", action="store_true")
    ap.add_argument("--session", type=Path, help="a session .jsonl file")
    ap.add_argument("--pointer", type=Path, help=argparse.SUPPRESS)  # for claude-print
    a = ap.parse_args()

    if a.pointer:
        return follow_pointer(a.pointer, to_screen if a.preview else Paper(), a.cut)
    path = a.session or newest_session()
    print(f"Following {path}", file=sys.stderr)
    output = to_screen if a.preview else to_paper
    log = Log(path)
    entries = last_exchanges(log.read(), a.last)
    try:
        while True:
            lines = [line for e in entries for line in render(e, a.cut)]
            if lines:
                send(lines, output)
            if a.once:
                break
            time.sleep(0.5)
            entries = log.read()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
