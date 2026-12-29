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
from glide.nudge import looks_busy
from glide.ptypump import State, pump
from glide.signals import clean_mirror
from hostprobe import PTY_DENIAL, needs
from ptyloop import end_session
from screenfix import SCREEN_COLS, SCREEN_ROWS, set_window_size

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

# A full-screen harness. It writes one run-log line, then paints a frame that
# starts with a clear escape: the status line carries a busy marker, so the
# screen shows work while the run log says nothing. "loop" repaints the frame
# forever, so the console keeps growing; "once" paints a single frame, so the
# screen freezes with the marker still on it. The frame is the size of a
# screen, so the status line is far from the end of the console stream and the
# old tail read would have missed it.
FRAME_HARNESS = """
import os, select, sys, time, tty

log, seen, mode = sys.argv[1], sys.argv[2], sys.argv[3]
tty.setraw(0)
with open(log, "a") as handle:
    handle.write("working\\n")
buf = b""
painted = False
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
            buf = b""
            continue
        buf += char
    if mode == "loop" or not painted:
        body = ["filler %d" % n for n in range(2, 24)]
        frame = "\\n".join(["working (esc to interrupt)"] + body + ["> "])
        sys.stdout.write("\\x1b[2J\\x1b[H" + frame)
        sys.stdout.flush()
        painted = True
"""

# The quiet interval the case runs with. Long enough that a growing console is
# still alive, short enough that the recovery line lands inside the window.
SHORT_QUIET_S = 0.4

# The window every case waits out. A line that must not arrive can only be
# shown missing by waiting for it.
WINDOW_S = 4.0

# The engine writes the sidecar from its forwarding loop, which polls on a
# one-second clock. A test does not need to wait on that clock, and a loaded
# machine can delay a poll, so the case shortens it and waits for the line it
# needs with a bound, instead of reading the sidecar after a fixed window.
FAST_POLL_S = 0.02
LINE_BOUND_S = 10.0
LINE_POLL_S = 0.05


@needs(PTY_DENIAL)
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
        # The harness creates the file before it writes the text, so a file that
        # exists can still be empty. Wait for the text itself, with a bound.
        deadline = time.time() + DELIVER_WITHIN_S
        text = ""
        while time.time() < deadline and "REMINDER" not in text:
            text = seen.read_text() if seen.is_file() else ""
            time.sleep(0.1)
        assert "REMINDER" in text, "the reminder never reached the harness"
    finally:
        end_session(proc, thread, master, devnull, operator)


def _drive_frame_harness(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str, expect: str = ""
) -> tuple[str, str]:
    """Run the real forwarding loop against a full-screen harness.

    Args:
        tmp_path: The per-test temporary directory.
        monkeypatch: The patch fixture, used to shorten the quiet interval.
        mode: ``"loop"`` to repaint the frame forever, ``"once"`` to paint one
            frame and then stop, so the screen freezes.
        expect: Text the sidecar must carry. When it is given, the case waits
            for it, because the engine writes the sidecar from its forwarding
            loop and a line that is late is not a line that is missing.

    Returns:
        What the harness received on its input, and the run's sidecar text.
    """
    monkeypatch.setattr(ptypump, "GRACE_S", 0.1)
    monkeypatch.setattr(ptypump, "QUIET_S", SHORT_QUIET_S)
    monkeypatch.setattr(ptypump, "POLL_S", FAST_POLL_S)
    log = tmp_path / "step-task-r1.log"
    seen = tmp_path / "seen.txt"
    tui = tmp_path / "step-task-r1.tui.log"
    sidecar = tmp_path / "reminders.log"
    script = tmp_path / "harness.py"
    script.write_text(FRAME_HARNESS)

    master, slave = pty.openpty()
    set_window_size(master, SCREEN_ROWS, SCREEN_COLS)
    proc = subprocess.Popen(  # noqa: S603 - argv list, no shell
        [sys.executable, str(script), str(log), str(seen), mode],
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
        # A line that must not arrive can only be shown missing by waiting for
        # it, so the wait is a fixed window and not a signal. A line that must
        # arrive is waited for with a bound, because the engine writes it from
        # its forwarding loop and a late line is not a missing line.
        start = time.monotonic()
        window_end = start + WINDOW_S
        deadline = start + LINE_BOUND_S
        text = ""
        while time.monotonic() < deadline:
            text = sidecar.read_text() if sidecar.is_file() else ""
            if time.monotonic() >= window_end and (not expect or expect in text):
                break
            time.sleep(LINE_POLL_S)
        if expect and expect not in text:
            harness = tui.read_bytes().decode("utf-8", "replace").strip()
            pytest.fail(
                f"the engine never wrote {expect!r} in {LINE_BOUND_S:.0f} s; "
                f"the harness exited {proc.poll()}; it wrote: {harness[-300:]!r}"
            )
    finally:
        end_session(proc, thread, master, devnull, operator)
    return (
        seen.read_text() if seen.exists() else "",
        sidecar.read_text() if sidecar.is_file() else "",
    )


@needs(PTY_DENIAL)
def test_a_busy_screen_holds_the_reminder_for_one_quiet_interval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A repainting busy screen holds one reminder for one quiet interval, then not.

    The status line is written at the start of every frame, so it never reaches
    the end of the console stream, while it is current on screen. The engine read
    the end of the stream, called busy work idle, and both the reminder and the
    recovery line fired while five subagents were still running.

    The busy hold on the reminder has an age, like the recovery line's. A screen
    that repaints forever kept the marker on screen for the whole run, so the
    reminder was never typed (glide issue #89). After one quiet interval of
    continuous busy the reminder is typed, and the hold is recorded as ``busy-tail``
    before it.

    Source: pumpreminder.py, "A console still showing turn markers belongs to an
    agent that is mid-thought", and ptypump.py, "A live TUI repaints its console
    forever".
    """
    typed, sidecar = _drive_frame_harness(tmp_path, monkeypatch, "loop", "reminder #1")
    assert "REMINDER" in typed
    assert "suppressed by busy-tail" in sidecar
    assert sidecar.count("suppressed by busy-tail") == 1
    assert sidecar.index("suppressed by busy-tail") < sidecar.index("reminder #1")
    assert "busy-screen" in sidecar
    capture = (tmp_path / "step-task-r1.tui.log").read_bytes()
    assert "esc to interrupt" in capture.decode()
    assert not looks_busy(clean_mirror(capture))


@needs(PTY_DENIAL)
def test_the_busy_hold_ends_by_age(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A screen that repaints forever cannot hide a stall for ever.

    The busy marker never leaves a live TUI's screen, and the screen keeps
    changing, so the hold on the recovery line used to last as long as the
    program repainted. A stall behind a repainting screen was then invisible:
    the engine said nothing, and the line that is the only way back from a
    stall never came.

    The hold now has an age. After one quiet interval of continuous busy the
    recovery line is written anyway, and the wait is recorded as
    ``busy-screen-timeout``.

    Source: the Argus philosophy, belief 4, "never buy quiet with a wrong
    action", and ptypump.py, "a finished-but-silent step sat there for hours".
    """
    _typed, sidecar = _drive_frame_harness(
        tmp_path, monkeypatch, "loop", "still no completion signal"
    )
    assert "still no completion signal" in sidecar
    assert "busy-screen-timeout" in sidecar
    assert "the engine could not confirm progress" in sidecar


@needs(PTY_DENIAL)
def test_a_frozen_busy_screen_still_gets_the_recovery_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A screen that stopped changing is a stall, and a stall must be reported.

    The busy marker is still on the frozen screen, but the console is not
    growing, so the marker no longer counts as work. The recovery line is the
    operator's way back, so it must arrive.

    Source: the Argus philosophy, belief 4, "never buy quiet with a wrong
    action", and ptypump.py, "a finished-but-silent step sat there for hours".
    """
    _typed, sidecar = _drive_frame_harness(
        tmp_path, monkeypatch, "once", "still no completion signal"
    )
    assert "still no completion signal" in sidecar
