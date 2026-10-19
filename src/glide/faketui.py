# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A fake TUI, as source text, for the scripted reminder checks.

Kept as its own module so :mod:`glide.nudgecheck` stays inside the size ceiling,
and kept as *text* rather than a real entry point because it is a fixture, not
part of the engine.

Two details are load-bearing and easy to get wrong:

* **It puts its own terminal in raw mode.** A real TUI does. Without that, the
  line discipline rewrites the engine's carriage return as a newline and echoes
  it, so a fixture counting ``\\r`` never sees one and the check passes or fails
  for a reason that has nothing to do with the engine.
* **It can be told to need more than one Enter.** That is the only way to exercise
  the case where a TUI accepts the text and drops the Enter, which is a real and
  upstream-closed CLI behaviour (opencode issue 20529).

## Does not own

The checks themselves — :mod:`glide.nudgecheck`.
"""

from __future__ import annotations

# argv: run log, seen-file, required Enters, banner, signal word, nonce.
FAKE_TUI = """
import os, select, sys, time, tty

log, seen, need, banner = sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[4]
tty.setraw(0)
# A real agent writes to its run log as it works, and the engine reads a non-empty
# run log as "the input channel exists". A fixture that never writes one tests
# nothing: every reminder stays gated shut behind the not-started check.
with open(log, "a") as handle:
    handle.write("working\\n")
if banner:
    print(banner, flush=True)
print("tui ready", flush=True)
deadline, buf, enters = time.time() + 20.0, b"", 0
while time.time() < deadline:
    ready, _, _ = select.select([0], [], [], 0.2)
    if not ready:
        # A live TUI repaints its screen forever, so a banner is written again
        # and again. The engine reads the current screen, and a busy marker
        # counts only while the console still grows: a banner printed once and
        # never again is a frozen screen, which is a stall and not work.
        if banner:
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
