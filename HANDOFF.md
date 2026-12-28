# POS printer: handoff

_Last updated 2026-12-27._

Drives an Epson TM-T88V (M244A) receipt printer over USB from Python. Its main
use is printing Claude Code conversations live, as replies stream in.

## Status

| Piece | State |
|---|---|
| Printing a conversation | Works on paper |
| Streaming replies | Works on paper, but came out in jerky bursts |
| Even, line-by-line pacing | Written to fix the jerkiness. Seen in preview only, **not yet confirmed on paper** |
| Offline tests | 56 passed |
| Hardware tests | 12 skipped in that run; not rerun since the streaming and pacing changes |

The project is not a git repository, so there is no history to roll back to.

## Next steps

1. Start a fresh `claude-print`, ask for several long paragraphs, and judge the
   pacing on paper. Adjust `LINE_SECONDS` in `follow.py` if needed.
2. Check the cut still lands after the last line of a paced reply.
3. Run the hardware tests (below).
4. Consider `git init`. `.gitignore` is already in place.

## Setup

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
sudo cp 70-epson-escpos.rules /etc/udev/rules.d/
sudo udevadm control --reload && sudo udevadm trigger
ln -s "$PWD/claude-print" ~/.local/bin/claude-print
```

The udev rule gives the `lp` group access to Epson USB devices, so your user must
be in `lp`. On the current machine the rule and the symlink are already installed.

## Use

```sh
claude-print                       # same arguments as claude; prints as you chat
FOLLOW_ARGS="--cut --preview" claude-print   # no paper; output goes to the log
.venv/bin/python follow.py --last 1 --once --preview   # show the last exchange
.venv/bin/python scroll.py --print # print the decorative scroll
```

- `claude-print` writes its log to `~/.cache/claude-print.log`, replaced each run.
- Setting `FOLLOW_ARGS` replaces the default, `--cut`, so include it if you want cuts.
- Restart `claude-print` after editing the code. A running session keeps the old version.

## Files

| File | Purpose |
|---|---|
| `claude-print` | Starts `claude` with two hooks, and `follow.py` alongside it |
| `follow.py` | Turns the conversation into printable lines and prints them |
| `printer.py` | Thin layer over python-escpos: USB detection, status, image fitting |
| `scroll.py` | Draws `scroll.png`, a made-up mystical scroll, and optionally prints it |
| `conftest.py`, `tests/` | Offline and hardware tests |

## How live printing works

1. `claude-print` creates a private temp folder holding `session` and `stream`.
2. A `SessionStart` hook writes the session log's path and size to `session`, so
   resumed conversations are not reprinted.
3. A `MessageDisplay` hook appends each batch of reply text to `stream`.
4. `follow.py` reads both. The stream supplies reply text. The session log supplies
   prompts, thinking, tool calls and cuts, plus any reply text the stream missed.
5. Lines are queued and printed one at a time.
6. When Claude exits, `session` is deleted and `follow.py` prints what is left.

Things that are easy to break:

- **No double printing.** The `Live` class matches streamed text to logged text by
  prefix, because the hook's message ids don't match the log's.
- **Partial Markdown must only grow.** `markdown(text, done=False)` may add lines but
  never change earlier ones, since those are already on paper.
- **The hook must be quick and silent.** Claude waits for it before showing each batch.
- **Tool commands and results are not printed**, as they can contain secrets. Only
  the tool name and a short description are.

## Settings in `follow.py`

| Name | Value | Meaning |
|---|---|---|
| `LINE_SECONDS` | 0.25 | Slowest pace per line; lower is snappier |
| `CATCH_UP_SECONDS` | 2.5 | Speeds up when the backlog would take longer than this |
| `IDLE_SECONDS` | 3 | Disconnects after this long, freeing the printer |
| `RETRY_SECONDS` | 5 | Wait between retries when the printer has a problem |
| `MAX_LINES` | varies | Length limits for prompts, thinking, replies and code |

## Tests

```sh
.venv/bin/python -m pytest                    # offline, under a second
.venv/bin/python -m pytest --hardware         # uses paper
.venv/bin/python -m pytest --interactive -s   # also asks you to touch the printer
```

Quit `claude-print` before running hardware tests: they don't use its printer lock.

## Known limits

- Text arrives by completed line, and a whole paragraph counts as one line. Word-by-word
  printing isn't available from this hook.
- The newest lines sit below the tear bar until more paper feeds.
- Opening the USB connection takes about 250 ms, which is why it stays open during a reply.
- If the printer fails partway through a line, that line may print twice after recovery.
- `follow.py` run by hand has no stream, so it prints each reply once complete, unpaced.
- `scroll.py` also ignores the printer lock, so don't print it during a live reply.
