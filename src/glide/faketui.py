# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A fake TUI, as source text, for the scripted reminder checks.

Kept as its own module so :mod:`glide.nudgecheck` stays inside the size ceiling,
and kept as *text* rather than a real entry point because it is a fixture, not
part of the engine.

Three details are load-bearing and easy to get wrong:

* **It puts its own terminal in raw mode.** A real TUI does. Without that, the
  line discipline rewrites the engine's carriage return as a newline and echoes
  it, so a fixture counting ``\\r`` never sees one and the check passes or fails
  for a reason that has nothing to do with the engine.
* **It can be told to need more than one Enter.** That is the only way to exercise
  the case where a TUI accepts the text and drops the Enter, which is a real and
  upstream-closed CLI behaviour (opencode issue 20529).
* **It can paint a full-screen frame.** The engine reads the current screen, so
  a turn marker at the top of a frame is only found by the screen read. A fake
  TUI that appends a line never exercises that path, so the frame is what makes
  the check cover it.

## Does not own

The checks themselves — :mod:`glide.nudgecheck`.
"""

from __future__ import annotations

# argv: run log, seen-file, required Enters, banner, signal word, nonce, frame.
FAKE_TUI = """
import os, select, sys, time, tty

log, seen, need, banner = sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[4]
frame = len(sys.argv) > 7 and sys.argv[7] == "1"
tty.setraw(0)
# A real agent writes to its run log as it works, and the engine reads a non-empty
# run log as "the input channel exists". A fixture that never writes one tests
# nothing: every reminder stays gated shut behind the not-started check.
with open(log, "a") as handle:
    handle.write("working\\n")


def paint():
    # A full-screen program repaints: a clear, a cursor-home, and a frame whose
    # status line is at the top. The engine reads the current screen, so this is
    # the shape it has to read, and the marker is far from the end of the
    # console stream.
    body = "\\n".join("filler %d" % n for n in range(2, 24))
    return "\\x1b[2J\\x1b[H" + banner + "\\n" + body + "\\n> "


if frame:
    print(paint(), flush=True)
elif banner:
    print(banner, flush=True)
print("tui ready", flush=True)
deadline, buf, enters = time.time() + 20.0, b"", 0
while time.time() < deadline:
    ready, _, _ = select.select([0], [], [], 0.2)
    if not ready:
        # A live program keeps its console growing, so the banner is written
        # again and again. The engine reads the current screen, and a busy
        # marker counts only while the console still grows, so the repeat is
        # what makes this case model a live program.
        if frame:
            print(paint(), flush=True)
        elif banner:
            print(banner, flush=True)
        continue
    char = os.read(0, 1)
    if not char:
        break
    if char == b"\\r":
        enters += 1
        if enters < need:
            print("enter ignored", flush=True)
            continue
        with open(seen, "w") as handle:
            handle.write(buf.decode("utf-8", "replace"))
        with open(log, "a") as handle:
            handle.write("%s %s\\n" % (sys.argv[5], sys.argv[6]))
        print("submitted", flush=True)
        time.sleep(300)
        break
    buf += char
"""

__all__ = ["FAKE_TUI"]
