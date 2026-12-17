# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Closing a harness also closes everything it started.

Source: attach.py ("terminate") and ptysession.py. Signalling only the harness
pid left its tool and subprocess children running after the step closed.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time

import pytest

from glide import ptysession
from glide.attach import terminate

# A harness that starts one child and waits for it. The child is a separate
# process, the kind a tool call leaves running.
HARNESS = (
    "import subprocess, sys\n"
    "child = subprocess.Popen(['sleep', '300'])\n"
    "print(child.pid, flush=True)\n"
    "child.wait()\n"
)


def _gone(pid: int) -> bool:
    """Return whether a process has exited, zombies included."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    state = subprocess.run(
        ["ps", "-o", "stat=", "-p", str(pid)],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    return state.startswith("Z")


def _wait_gone(pid: int, seconds: float = 10.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if _gone(pid):
            return True
        time.sleep(0.05)
    return _gone(pid)


@pytest.mark.parametrize("own_session", [False, True])
def test_terminate_stops_the_children_of_the_harness(own_session: bool) -> None:
    """A child the harness started is gone once the step is closed.

    The harness owns a session when it runs on a pty, and shares the engine's
    session when it runs plainly. Both must close the child.
    """
    proc = subprocess.Popen(
        [sys.executable, "-c", HARNESS],
        stdout=subprocess.PIPE,
        start_new_session=own_session,
    )
    assert proc.stdout is not None
    child = int(proc.stdout.readline())
    try:
        terminate(proc)
        assert _wait_gone(child), "the harness child is still running"
    finally:
        if not _gone(child):
            os.kill(child, 9)
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def test_reap_closes_the_children_of_a_lingering_pty_harness(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A harness that outlives its reap window takes its children with it."""
    monkeypatch.setattr(ptysession, "REAP_TIMEOUT_S", 0.5)
    proc = subprocess.Popen(
        [sys.executable, "-c", HARNESS],
        stdout=subprocess.PIPE,
        start_new_session=True,
    )
    assert proc.stdout is not None
    child = int(proc.stdout.readline())
    try:
        ptysession.reap(proc)
        assert _wait_gone(child), "the harness child is still running"
    finally:
        if not _gone(child):
            os.kill(child, 9)
        if proc.poll() is None:
            proc.kill()
            proc.wait()
