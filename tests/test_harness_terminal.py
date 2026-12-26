# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The harness runs on a terminal it owns, so a resize reaches it.

Source: ``glide/ptysession.py``, "the harness must own the terminal it is given".

The failure this pins, seen in a live run: a harness TUI rendered at the right
size and then never reflowed when the operator resized the window. The pty *was*
resized — ``set_winsize`` does exactly that on every SIGWINCH — but the harness
was never told, because a window-size change is delivered to the terminal's
foreground process group, and a pty that no session owns as its controlling
terminal has none. The child was a TUI on a terminal it did not own.

Both halves are asserted, because either alone can pass by accident: the child
must lead a controlling terminal, and a real ``TIOCSWINSZ`` on its pty must
arrive as SIGWINCH carrying the size the kernel reports back.

## Does not own

The forwarding loop and its auto-exit gate — :mod:`glide.ptypump`. The operator's
own terminal modes — the raw-mode and restore assertions in
:mod:`tests.test_terminal_contract`.
"""

from __future__ import annotations

import fcntl
import os
import pty
import struct
import subprocess
import sys
import termios
import time
from pathlib import Path

import pytest

from glide.ptysession import HAVE_PTY, spawn
from hostprobe import PTY_DENIAL, needs

# A stand-in harness. It installs its resize handler *before* announcing itself,
# so a test that waits for the announcement cannot race a resize into the gap. It
# reports the group that owns its terminal: on a pty no session owns, asking for
# that group fails, which is the defect itself. Rows come first, the order
# ``struct winsize`` packs them in.
FAKE_HARNESS = """
import fcntl, os, signal, struct, sys, termios, time

out = sys.argv[1]


def report(tag):
    raw = fcntl.ioctl(0, termios.TIOCGWINSZ, b"\\0" * 8)
    rows, cols = struct.unpack("HHHH", raw)[:2]
    try:
        pgrp = os.tcgetpgrp(0)
    except OSError:
        pgrp = -1
    with open(out, "a") as handle:
        handle.write("%s %d %d %d\\n" % (tag, rows, cols, pgrp))


signal.signal(signal.SIGWINCH, lambda *_: report("winch"))
report("start")
while True:
    time.sleep(0.05)
"""

# The operator's terminal as the engine sees it at spawn, and the size a drag of
# the window edge would produce. Rows first: the order ``TIOCSWINSZ`` takes and
# the order the harness writes.
OPERATOR_SIZE = (24, 80)
RESIZED_SIZE = (40, 132)

# How long to wait for the harness to report an event, and how often to look.
WAIT_S = 15.0
POLL_S = 0.05


def _set_size(fd: int, rows_cols: tuple[int, int]) -> None:
    """Set a pty's window size.

    Args:
        fd: The pty descriptor.
        rows_cols: Rows, then columns.
    """
    rows, cols = rows_cols
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))


def _spawn_harness(root: Path) -> tuple[subprocess.Popen[bytes], int, Path]:
    """Run the engine's own pty spawn around the stand-in harness.

    The operator's side of the pair exists to be copied: the engine mirrors the
    size it finds there into the child's pty, so the harness is expected to
    report ``OPERATOR_SIZE`` before anything is resized.

    Args:
        root: The test's temp directory.

    Returns:
        The running child, the pty master descriptor, and the harness's report
        file.
    """
    seen = root / "harness.log"
    operator_master, operator_slave = pty.openpty()
    _set_size(operator_master, OPERATOR_SIZE)
    try:
        proc, master = spawn(
            [sys.executable, "-c", FAKE_HARNESS, str(seen)],
            str(root),
            None,
            operator_slave,
        )
    finally:
        os.close(operator_slave)
        os.close(operator_master)
    return proc, master, seen


def _reports(path: Path) -> dict[str, tuple[int, int, int]]:
    """Read the harness's reports so far, keyed by the event that produced them.

    Args:
        path: The harness's report file.

    Returns:
        Event name to ``(rows, cols, controlling pgrp)``. An event the harness
        has not reported is simply absent, so a caller waits by polling for it.
    """
    found: dict[str, tuple[int, int, int]] = {}
    try:
        text = path.read_text()
    except OSError:
        return found
    for line in text.splitlines():
        tag, rows, cols, pgrp = line.split()
        found[tag] = (int(rows), int(cols), int(pgrp))
    return found


def _wait_for(path: Path, tag: str) -> tuple[int, int, int]:
    """Poll for one report, failing with what did arrive if it never comes.

    Args:
        path: The harness's report file.
        tag: The event to wait for.

    Returns:
        ``(rows, cols, controlling pgrp)`` for that event.

    Raises:
        AssertionError: The harness never reported it. The message names the
            events it did report, because "no resize arrived" and "the harness
            died at startup" are different problems.
    """
    deadline = time.monotonic() + WAIT_S
    while time.monotonic() < deadline:
        found = _reports(path)
        if tag in found:
            return found[tag]
        time.sleep(POLL_S)
    events = sorted(_reports(path))
    raise AssertionError(f"harness never reported {tag!r}; it wrote {events}")


def _stop(proc: subprocess.Popen[bytes], master: int) -> None:
    """Take the harness and its pty down, whatever the assertions decided.

    Args:
        proc: The running child.
        master: The pty master descriptor.
    """
    proc.kill()
    proc.wait(timeout=WAIT_S)
    os.close(master)


@needs(PTY_DENIAL)
@pytest.mark.skipif(not HAVE_PTY, reason="needs a pty, which this platform lacks")
class TestHarnessOwnsItsTerminal:
    """The harness leads the pty it runs on, and a resize reaches it."""

    def test_the_harness_leads_the_terminal_it_was_given(self, tmp_path: Path) -> None:
        """A harness on an unowned pty is the defect; it must lead this one.

        This is the half a size mirror cannot fake. The engine copies the
        operator's size at spawn, so a harness with no controlling terminal still
        starts at the right size and then never hears another word. Asking for
        the terminal's foreground group is what tells those two apart.
        """
        proc, master, seen = _spawn_harness(tmp_path)
        try:
            rows, cols, pgrp = _wait_for(seen, "start")
            assert pgrp == os.getpgid(proc.pid)
            assert (rows, cols) == OPERATOR_SIZE
        finally:
            _stop(proc, master)

    def test_a_resize_arrives_as_a_signal(self, tmp_path: Path) -> None:
        """What the operator is owed when they drag the edge of the window.

        The size is written into the pty the engine made, which is what
        ``set_winsize`` does behind the engine's own SIGWINCH handler, and the
        size asserted is the one the kernel reports to the child — so a terminal
        that took the change without telling anybody cannot pass.
        """
        proc, master, seen = _spawn_harness(tmp_path)
        try:
            _wait_for(seen, "start")
            _set_size(master, RESIZED_SIZE)
            rows, cols, _ = _wait_for(seen, "winch")
            assert (rows, cols) == RESIZED_SIZE
        finally:
            _stop(proc, master)
