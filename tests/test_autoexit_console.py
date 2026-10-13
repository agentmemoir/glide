# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Auto-exit must survive a TUI that keeps repainting after the signal.

The failure this pins: a harness wrote its completion signal to the run log and
then sat in its TUI. The TUI's spinner repainted the console on every poll, each
poll saw the console capture grow, and the auto-exit stability counter reset to
zero forever. The signal was durable in the run log and the session still never
closed; the finished step idled for hours.

Source: ``glide/ptypump.py`` and ``glide/attach.py``.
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

# Writes the signal, then repaints its console forever, like a real TUI spinner.
ANIMATED_HARNESS = f"""
import sys, time
open(sys.argv[1], 'a').write('STEP_DONE {NONCE}\\n')
for i in range(100000):
    sys.stdout.write('\\rspinner %d ' % i)
    sys.stdout.flush()
    time.sleep(0.05)
"""

# A generous failure bound, not a performance claim: the wait ends the moment the
# session closes, so it only elapses when the engine never closes one. A loaded
# machine can delay the forwarding loop, but it cannot keep a session open.
CLOSE_BOUND_S = 60.0

# How often the close wait re-checks the session.
CLOSE_POLL_S = 0.05

# The forwarding loop polls on a one-second clock. A test does not need to wait
# on that clock: shortening it completes a correct close in milliseconds, so the
# failure bound keeps large headroom and a loaded machine cannot push a correct
# close past it. The bound alone would only widen the bet.
FAST_POLL_S = 0.02

# How long a test observes a session that must *stay* open.
STAY_OPEN_OBSERVE_S = 10.0


def wait_for_close(
    proc: subprocess.Popen[bytes], thread: threading.Thread, message: str
) -> None:
    """Wait for an attached session to close, failing with the elapsed time.

    Synchronizes on the observable outcome — the child process exiting and the
    forwarding loop ending — with a bounded deadline, rather than sleeping a
    fixed time and asserting the thread is dead. On a loaded machine a fixed
    wait can expire while the engine is still closing the session correctly.

    Args:
        proc: The attached child.
        thread: The thread driving the forwarding loop.
        message: What a timeout means.
    """
    start = time.monotonic()
    deadline = start + CLOSE_BOUND_S
    while time.monotonic() < deadline:
        if proc.poll() is not None and not thread.is_alive():
            return
        time.sleep(CLOSE_POLL_S)
    elapsed = time.monotonic() - start
    pytest.fail(f"{message} (waited {elapsed:.1f}s, bound {CLOSE_BOUND_S:.0f}s)")


def test_console_repaints_do_not_hold_the_session_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A quiet run-log signal closes the session while the TUI animates.

    The console is a signal channel, not a progress channel. Treating its
    repaints as growth is what held a finished step open.
    """
    monkeypatch.setattr(ptypump, "GRACE_S", 0.1)
    monkeypatch.setattr(ptypump, "POLL_S", FAST_POLL_S)
    log = tmp_path / "step-task-r1.log"
    log.write_text("agent is working\n")
    tui = tmp_path / "step-task-r1.tui.log"
    script = tmp_path / "harness.py"
    script.write_text(ANIMATED_HARNESS)

    master, slave = pty.openpty()
    proc = subprocess.Popen(  # noqa: S603 - argv list, no shell
        [sys.executable, str(script), str(log)],
        stdin=slave,
        stdout=slave,
        stderr=slave,
        close_fds=True,
    )
    os.close(slave)
    state = State(log, tui, ["STEP_DONE"], NONCE, False, None)
    devnull = os.open(os.devnull, os.O_WRONLY)
    operator = os.open(os.devnull, os.O_RDONLY)

    def drive() -> None:
        with tui.open("wb") as capture:
            state.capture = capture
            pump(proc, master, operator, devnull, state)

    thread = threading.Thread(target=drive, daemon=True)
    thread.start()
    try:
        wait_for_close(proc, thread, "console repaints held the session open")
    finally:
        proc.kill()
        proc.wait()
        os.close(master)
        os.close(devnull)
        os.close(operator)


# Renders the signal on the console the way a real TUI does: the word and the
# nonce positioned by cursor escapes, with no newline, then repaints forever.
# Cleaning the capture deletes the escapes and joins the two tokens, which the
# run-log scanner cannot see. No signal ever reaches the run log.
CONSOLE_SIGNAL_HARNESS = f"""
import sys, time
sys.stdout.write('\\x1b[6;6HSTEP_DONE\\x1b[21;6H{NONCE} ')
sys.stdout.flush()
for i in range(100000):
    sys.stdout.write('\\rspinner %d ' % i)
    sys.stdout.flush()
    time.sleep(0.05)
"""


def test_console_only_signal_closes_while_tui_repaints(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A signal seen only on the console closes the session, repaints or not.

    The console is a signal channel; the run log is the progress channel. A
    console-only signal used to wait for the console to settle, which a live
    TUI never does, so the session was held open forever.
    """
    monkeypatch.setattr(ptypump, "GRACE_S", 0.1)
    monkeypatch.setattr(ptypump, "POLL_S", FAST_POLL_S)
    log = tmp_path / "step-task-r1.log"
    log.write_text("agent is working\n")
    tui = tmp_path / "step-task-r1.tui.log"
    script = tmp_path / "harness.py"
    script.write_text(CONSOLE_SIGNAL_HARNESS)

    master, slave = pty.openpty()
    proc = subprocess.Popen(  # noqa: S603 - argv list, no shell
        [sys.executable, str(script)],
        stdin=slave,
        stdout=slave,
        stderr=slave,
        close_fds=True,
    )
    os.close(slave)
    state = State(log, tui, ["STEP_DONE"], NONCE, False, None)
    devnull = os.open(os.devnull, os.O_WRONLY)
    operator = os.open(os.devnull, os.O_RDONLY)

    def drive() -> None:
        with tui.open("wb") as capture:
            state.capture = capture
            pump(proc, master, operator, devnull, state)

    thread = threading.Thread(target=drive, daemon=True)
    thread.start()
    try:
        wait_for_close(proc, thread, "a console-only signal never closed the session")
    finally:
        proc.kill()
        proc.wait()
        os.close(master)
        os.close(devnull)
        os.close(operator)


# Prints a blocked word on the console the way a real TUI does, writes nothing
# to the run log, then repaints forever. The blocked word must not end the step.
CONSOLE_BLOCKED_HARNESS = """
import sys, time
sys.stdout.write('\\x1b[6;6HSTEP_BLOCKED: \\x1b[21;6Hno progress')
sys.stdout.flush()
for i in range(100000):
    sys.stdout.write('\\rspinner %d ' % i)
    sys.stdout.flush()
    time.sleep(0.05)
"""


def test_console_only_blocked_does_not_close_the_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A blocked word on the console leaves the session running.

    Source: issue #17. The run log is the only source of a blocked completion, so
    a console-only one must not end the step while the agent is still working.
    """
    monkeypatch.setattr(ptypump, "GRACE_S", 0.1)
    log = tmp_path / "step-task-r1.log"
    log.write_text("agent is working\n")
    tui = tmp_path / "step-task-r1.tui.log"
    script = tmp_path / "harness.py"
    script.write_text(CONSOLE_BLOCKED_HARNESS)

    master, slave = pty.openpty()
    proc = subprocess.Popen(  # noqa: S603 - argv list, no shell
        [sys.executable, str(script)],
        stdin=slave,
        stdout=slave,
        stderr=slave,
        close_fds=True,
    )
    os.close(slave)
    state = State(log, tui, ["STEP_DONE"], NONCE, False, None)
    devnull = os.open(os.devnull, os.O_WRONLY)
    operator = os.open(os.devnull, os.O_RDONLY)

    def drive() -> None:
        with tui.open("wb") as capture:
            state.capture = capture
            pump(proc, master, operator, devnull, state)

    thread = threading.Thread(target=drive, daemon=True)
    thread.start()
    try:
        # An observation window, not a synchronization point: the test asserts
        # that nothing happens, and there is no event for a non-event. The
        # blocked word never matches the signal scan, so the stability counter
        # stays zero while the console repaints. A close slower than the window
        # would still pass, which is the residual limit of testing a non-event.
        thread.join(STAY_OPEN_OBSERVE_S)
        assert thread.is_alive(), "a console-only blocked word closed the session"
        assert proc.poll() is None
        assert state.stable == 0, "a blocked word counted as a completion signal"
    finally:
        proc.kill()
        proc.wait()
        os.close(master)
        os.close(devnull)
        os.close(operator)
