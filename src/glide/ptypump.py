# Copyright 2026 Agent Memoir Developers (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The forwarding loop for an attached pty session.

One iteration of the loop does four things: copy operator input into the pty,
copy console output out while capturing it, look for growth and for the
completion signal, and deliver the idle reminder if it is due. Growth in either
channel resets the auto-exit stability counter, which is what stops a mid-run
signal echo from closing a session that is still working.
"""

from __future__ import annotations

import contextlib
import os
import select
import subprocess
import time
from pathlib import Path
from typing import Any

from glide import reminder as reminder_mod
from glide.attach import (
    GRACE_S,
    POLL_S,
    STABLE_POLLS,
    SUBMIT_FIRST_S,
    SUBMIT_MAX_S,
    SUBMIT_RETRY_S,
    KillStep,
    poll_stable,
    terminate,
)
from glide.ptysession import set_winsize
from glide.quiet import QUIET_S, nudge_stderr, wanted_signal
from glide.signals import clean_mirror, log_done

# The in-memory console mirror is trimmed to the same window the signal scan
# reads, so a long session's memory use is bounded.
MIRROR_BYTES = 65536

_READ_SIZE = 65536


class State:
    """Everything the forwarding loop carries between polls."""

    def __init__(
        self,
        log_path: Path,
        tui_path: Path,
        when: list[str] | None,
        nonce: str | None,
        autosubmit: bool,
        reminder: dict[str, Any] | None,
    ) -> None:
        """Initialise the loop's carried state.

        Args:
            log_path: The step's run log.
            tui_path: The console capture file.
            when: The step's routing map keys, or ``None`` for an end step.
            nonce: The per-invocation token, or ``None``.
            autosubmit: Press Enter until the stage starts.
            reminder: Schedule override, for tests.
        """
        self.log_path = log_path
        self.tui_path = tui_path
        self.when = when
        self.nonce = nonce
        self.capture: Any = None
        self.mirror = bytearray()
        self.stable = 0
        self.last_key = (-1, -1)
        self.last_change = time.time()
        self.next_nudge = self.last_change + QUIET_S
        self.plan = reminder or reminder_mod.default_plan()
        self.remind_sent = 0
        self.resubmit_at: float | None = None
        self.last_operator = 0.0
        self.submit_base = file_size(log_path)
        self.submit_next = time.time() + SUBMIT_FIRST_S if autosubmit else None
        self.submit_stop = time.time() + SUBMIT_MAX_S
        self.stdin_open = True
        self.resize = False


def pump(
    proc: subprocess.Popen[bytes],
    master: int,
    stdin_fd: int,
    out_fd: int,
    state: State,
) -> None:
    """Run the forwarding loop until the child exits or is closed on a signal.

    Args:
        proc: The running child.
        master: The pty master descriptor.
        stdin_fd: The operator's stdin descriptor.
        out_fd: Where the console is echoed.
        state: The loop's carried state.

    Raises:
        KillStep: The operator pressed Ctrl-C. Propagated so the caller can tear
            the child down before converting it into an interrupted run.
    """
    wanted = wanted_signal(state.when, state.nonce)
    while True:
        if state.resize:
            state.resize = False
            set_winsize(master, stdin_fd)
        watched = [master] + ([stdin_fd] if state.stdin_open else [])
        try:
            ready, _, _ = select.select(watched, [], [], POLL_S)
        except (OSError, ValueError):
            ready = []
        if stdin_fd in ready:
            forward_stdin(master, stdin_fd, state)
        if master in ready:
            forward_console(master, out_fd, state)
        log_text, log_size = read_state(state.log_path)
        maybe_submit(master, state, log_size)
        key = (log_size, file_size(state.tui_path))
        grew = key != state.last_key
        if grew:
            state.last_key, state.last_change = key, time.time()
            state.next_nudge = state.last_change + QUIET_S
        mirror = clean_mirror(state.mirror)
        # The same predicate serves the run log and the console capture, so a
        # session the engine would close is a session it can route.
        done = log_done(log_text, state.when, state.nonce) or log_done(
            mirror, state.when, state.nonce
        )
        state.stable = poll_stable(done, grew, state.stable)
        returncode = proc.poll()
        if returncode is None and state.stable >= STABLE_POLLS:
            time.sleep(GRACE_S)
            terminate(proc)
            returncode = proc.poll()
        if returncode is not None:
            return
        maybe_remind(master, state, mirror, log_size, done)
        now = time.time()
        if returncode is None and not done and now >= state.next_nudge:
            nudge_stderr(state.log_path, wanted, state.nonce)
            state.next_nudge = now + QUIET_S


def forward_stdin(master: int, stdin_fd: int, state: State) -> None:
    """Copy one chunk of operator input into the pty.

    Args:
        master: The pty master descriptor.
        stdin_fd: The operator's stdin descriptor.
        state: The loop's carried state.

    Raises:
        KillStep: The chunk contained a Ctrl-C byte.
    """
    try:
        data = os.read(stdin_fd, _READ_SIZE)
    except OSError:
        data = b""
    if not data:
        state.stdin_open = False
        return
    # Any operator keystroke marks the session attended, which suppresses the
    # idle reminder for the rest of this invocation: a human at the keyboard is
    # the intended handler, so the engine never types into their input.
    state.last_operator = time.time()
    with contextlib.suppress(OSError):
        os.write(master, data)
    if b"\x03" in data:
        raise KillStep


def forward_console(master: int, out_fd: int, state: State) -> None:
    """Copy one chunk of console output out of the pty, echoing and capturing it.

    Args:
        master: The pty master descriptor.
        out_fd: Where the console is echoed.
        state: The loop's carried state.
    """
    try:
        chunk = os.read(master, _READ_SIZE)
    except OSError:
        chunk = b""
    if not chunk:
        return
    with contextlib.suppress(OSError):
        os.write(out_fd, chunk)
    if state.capture is not None:
        state.capture.write(chunk)
        state.capture.flush()
    state.mirror += chunk
    if len(state.mirror) > MIRROR_BYTES:
        del state.mirror[: len(state.mirror) - MIRROR_BYTES]


def maybe_submit(master: int, state: State, log_size: int) -> None:
    """Press Enter until the stage starts, for a TUI that only pre-fills.

    A single press is unreliable: the TUI is still loading for the first several
    seconds and swallows it. Stop as soon as the run log grows, which is the
    signal that the stage actually began.

    Args:
        master: The pty master descriptor.
        state: The loop's carried state.
        log_size: The run log's current size.
    """
    if state.submit_next is None:
        return
    if log_size > state.submit_base and log_size > 0:
        state.submit_next = None
        return
    now = time.time()
    if now < state.submit_next:
        return
    if now >= state.submit_stop:
        state.submit_next = None
        return
    with contextlib.suppress(OSError):
        os.write(master, b"\r")
    state.submit_next = time.time() + SUBMIT_RETRY_S


def maybe_remind(
    master: int, state: State, mirror: str, log_size: int, done: bool
) -> None:
    """Deliver the idle reminder if it is due and safe.

    The whole body is best-effort inside a guard. An exception here would
    otherwise propagate out of the pty path and make the caller re-spawn the
    harness, turning a scheduling detail into a double run.

    Args:
        master: The pty master descriptor.
        state: The loop's carried state.
        mirror: The cleaned console mirror.
        log_size: The run log's current size.
        done: Whether a signal is already visible.
    """
    try:
        now = time.time()
        if state.resubmit_at is not None and now >= state.resubmit_at:
            # The first Enter looked swallowed: no signal yet. Press once more,
            # then stop. Safe because a reminder only goes out when the operator
            # has never typed, so no partial human input can be submitted.
            if not done:
                with contextlib.suppress(OSError):
                    os.write(master, b"\r")
            state.resubmit_at = None
        if reminder_mod.looks_like_prompt(mirror):
            return
        if not reminder_mod.reminder_due(
            now,
            state.last_change,
            state.remind_sent,
            state.last_operator,
            state.plan,
            started=log_size > 0,
        ):
            return
        if not reminder_mod.deliver(master, state.plan["text"]):
            state.remind_sent = state.plan["max"]  # stop trying this run
            return
        state.remind_sent += 1
        resubmit = state.plan.get("resubmit_s", 0)
        state.resubmit_at = now + resubmit if resubmit else None
        reminder_mod.report(
            state.log_path,
            state.remind_sent,
            now - state.last_change,
            state.plan["text"],
        )
    except Exception:  # noqa: BLE001 - never abort the pty run
        pass


def read_state(log_path: Path) -> tuple[str, int]:
    """Read the run log and its size together.

    Args:
        log_path: The step's run log.

    Returns:
        The log text, and its size or ``-1`` when it does not exist yet. The two
        are read together so a size and a text can never describe different
        moments, which would make growth detection flap.
    """
    try:
        return log_path.read_text(), log_path.stat().st_size
    except OSError:
        return "", -1


def file_size(path: Path) -> int:
    """Return a file's size, or ``-1`` when it does not exist.

    Args:
        path: The file to measure.

    Returns:
        The size in bytes, or ``-1``.
    """
    try:
        return path.stat().st_size
    except OSError:
        return -1


__all__ = [
    "MIRROR_BYTES",
    "KillStep",
    "State",
    "file_size",
    "forward_console",
    "forward_stdin",
    "maybe_remind",
    "maybe_submit",
    "pump",
    "read_state",
]
