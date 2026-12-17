# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Signalling a harness together with everything it started.

A harness runs tools and subprocesses of its own. Signalling only the harness
pid leaves those running after the step closes, holding files and ports. A
harness on a pty leads its own process group, so the group reaches them. A
plain harness shares the engine's group, so its descendants are found in the
process table instead.
"""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import time
from typing import Any

# The last-resort signal. Windows has no SIGKILL, so it falls back to SIGTERM.
KILL_SIGNAL = getattr(signal, "SIGKILL", signal.SIGTERM)

# How often the harness and its descendants are checked while waiting.
_POLL_S = 0.05


def descendants(root: int) -> list[int]:
    """Return the pids a process started, directly or through other processes.

    Args:
        root: The process whose descendants are wanted.

    Returns:
        The descendant pids. Empty when the process table cannot be read.
    """
    try:
        listing = subprocess.run(
            ["ps", "-A", "-o", "pid=,ppid="],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    children: dict[int, list[int]] = {}
    for line in listing.splitlines():
        fields = line.split()
        if len(fields) == 2 and all(field.isdigit() for field in fields):
            children.setdefault(int(fields[1]), []).append(int(fields[0]))
    found: list[int] = []
    pending = [root]
    while pending:
        for child in children.get(pending.pop(), []):
            if child not in found:
                found.append(child)
                pending.append(child)
    return found


def _alive(pid: int, group: bool = False) -> bool:
    """Return whether a process, or a process group, still exists."""
    try:
        if group:
            os.killpg(pid, 0)
        else:
            os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def remaining(proc: Any, tree: list[int]) -> bool:
    """Return whether the harness, its group or any recorded descendant runs.

    Args:
        proc: The harness process. Checking it reaps it once it has exited.
        tree: The descendant pids recorded before the harness was signalled.

    Returns:
        ``True`` while anything is left to stop.
    """
    if proc.poll() is None:
        return True
    if hasattr(os, "killpg") and _alive(proc.pid, group=True):
        return True
    return any(_alive(pid) for pid in tree)


def send(proc: Any, sig: int, tree: list[int]) -> None:
    """Send one signal to the harness, its process group and its descendants.

    Args:
        proc: The harness process.
        sig: The signal number.
        tree: The descendant pids recorded before the harness was signalled.
    """
    with contextlib.suppress(OSError):
        proc.send_signal(sig)
    if hasattr(os, "killpg"):
        with contextlib.suppress(OSError):
            os.killpg(proc.pid, sig)
    for pid in tree:
        with contextlib.suppress(OSError):
            os.kill(pid, sig)


def wait_gone(proc: Any, tree: list[int], seconds: float) -> None:
    """Wait until nothing in the harness's tree runs, or the time runs out.

    Args:
        proc: The harness process.
        tree: The descendant pids recorded before the harness was signalled.
        seconds: The longest wait.
    """
    deadline = time.monotonic() + seconds
    while remaining(proc, tree) and time.monotonic() < deadline:
        time.sleep(_POLL_S)
