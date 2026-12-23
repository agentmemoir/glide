# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Signalling a harness together with everything it started.

A harness runs tools and subprocesses of its own. Signalling only the harness
pid leaves those running after the step closes, holding files and ports. A
harness on a pty leads its own process group, so the group reaches them. A
plain harness shares the engine's group, so its descendants are found in the
process table instead.

A short command with a deadline, such as a hook or a probe, goes through
:func:`run_bounded`, which stops the command's whole group at that deadline.
"""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import IO, Any

# The last-resort signal. Windows has no SIGKILL, so it falls back to SIGTERM.
KILL_SIGNAL = getattr(signal, "SIGKILL", signal.SIGTERM)

# How often the harness and its descendants are checked while waiting.
_POLL_S = 0.05

# How long a bounded command gets to end after SIGTERM before it is killed.
_STOP_S = 1.0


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


def run_bounded(
    argv: Sequence[str],
    timeout: float,
    *,
    cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
    stdout: int | IO[bytes] = subprocess.PIPE,
    stderr: int = subprocess.PIPE,
) -> subprocess.CompletedProcess[bytes]:
    """Run one command to its end, and stop all of it when it passes its deadline.

    ``subprocess.run`` kills only the command itself, and what the command started
    keeps running after the caller has moved on. Here the command leads its own
    session, so its process group is stopped with it. The same happens when the
    engine is interrupted while it waits. A command that ends by itself is left
    alone, and so is anything it started on purpose.

    Args:
        argv: The command, as an argument list.
        timeout: Seconds the command may take.
        cwd: The working directory for the command.
        env: The command's environment, or ``None`` to inherit.
        stdout: Where its output goes. Captured by default.
        stderr: Where its error output goes. Captured by default.

    Returns:
        The exit status and the captured output, as bytes.

    Raises:
        OSError: The command could not start.
        subprocess.TimeoutExpired: It passed its deadline and was stopped.
    """
    with subprocess.Popen(  # noqa: S603 - argv list, never a shell string
        argv, stdout=stdout, stderr=stderr, cwd=cwd, env=env, start_new_session=True
    ) as proc:
        try:
            out, err = proc.communicate(timeout=timeout)
        except BaseException:
            _stop(proc)
            raise
    return subprocess.CompletedProcess(argv, proc.returncode, out, err)


def _stop(proc: subprocess.Popen[bytes]) -> None:
    """Stop a bounded command and its group, by force when it does not end."""
    tree: list[int] = []
    try:
        if proc.poll() is None:
            tree = descendants(proc.pid)
        send(proc, signal.SIGTERM, tree)
        wait_gone(proc, tree, _STOP_S)
    finally:
        if remaining(proc, tree):
            send(proc, KILL_SIGNAL, tree)
