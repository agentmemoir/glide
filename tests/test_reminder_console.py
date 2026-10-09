# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The idle reminder must fire while the TUI keeps repainting.

The failure this pins: a harness wrote its run log once, then sat in its TUI.
The TUI repainted the console on every poll, each poll saw the console capture
grow, and the idle clock reset to zero forever. No completion signal was ever
written and the reminder never fired, so a finished-but-silent step idled for
hours while the audit recorded only ``too-early (0s quiet)``.

The run log is the only progress channel; the console is a signal channel. A
test that lets the console go quiet cannot catch this, because the bug only
appears when the console never does.

Source: ``glide/ptypump.py``.
"""

from __future__ import annotations

import os
import pty
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from glide import ptypump
from glide.ptypump import State, pump

NONCE = "a1b2c3d4"

# A signal word no real stage declares, so the case can never route anywhere.
SIGNAL = "STEP_DONE"

# A schedule compressed enough to run in seconds.
FAST = {
    "first_s": 0.5,
    "backoff": 1.0,
    "max": 2,
    "total_max": 8,
    "resubmit_s": 0.3,
    "submit_tries": 1,
    "operator_grace_s": 0.0,
    "text": "REMINDER",
    "enabled": True,
}

# Writes one run-log line, then repaints its console forever. It records the
# first Enter-terminated line it receives on stdin, which is the reminder.
REPAINTING_HARNESS = """
import os, select, sys, time, tty

log, seen = sys.argv[1], sys.argv[2]
tty.setraw(0)
with open(log, "a") as handle:
    handle.write("working\\n")
buf, spinner = b"", 0
deadline = time.time() + 20.0
while time.time() < deadline:
    ready, _, _ = select.select([0], [], [], 0.05)
    if ready:
        char = os.read(0, 1)
        if not char:
            break
        if char in (b"\\r", b"\\n"):
            with open(seen, "w") as handle:
                handle.write(buf.decode("utf-8", "replace"))
            break
        buf += char
    spinner += 1
    sys.stdout.write("\\rspinner %d " % spinner)
    sys.stdout.flush()
    time.sleep(0.05)
"""

# A ceiling on the case. The reminder arrives in about a second; anything after
# this is a failure to deliver, not a slow pass.
DELIVER_WITHIN_S = 10.0


def test_console_repaints_do_not_hold_the_reminder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A repainting console does not stop the reminder from being delivered.

    The harness never writes the run log again after its first line, so the only
    channel that grows is the console capture. The reminder must still arrive.
    """
    monkeypatch.setattr(ptypump, "GRACE_S", 0.1)
    log = tmp_path / "step-task-r1.log"
    seen = tmp_path / "seen.txt"
    tui = tmp_path / "step-task-r1.tui.log"
    script = tmp_path / "harness.py"
    script.write_text(REPAINTING_HARNESS)

    master, slave = pty.openpty()
    proc = subprocess.Popen(  # noqa: S603 - argv list, no shell
        [sys.executable, str(script), str(log), str(seen)],
        stdin=slave,
        stdout=slave,
        stderr=slave,
        close_fds=True,
    )
    os.close(slave)
    state = State(log, tui, [SIGNAL], NONCE, False, dict(FAST))
    devnull = os.open(os.devnull, os.O_WRONLY)
    operator = os.open(os.devnull, os.O_RDONLY)

    def drive() -> None:
        with tui.open("wb") as capture:
            state.capture = capture
            pump(proc, master, operator, devnull, state)

    thread = threading.Thread(target=drive, daemon=True)
    thread.start()
    try:
        deadline = time.time() + DELIVER_WITHIN_S
        while time.time() < deadline and not seen.exists():
            time.sleep(0.1)
        assert seen.exists(), "the reminder never reached the harness"
        assert "REMINDER" in seen.read_text()
    finally:
        proc.kill()
        proc.wait()
        os.close(master)
        os.close(devnull)
        os.close(operator)
