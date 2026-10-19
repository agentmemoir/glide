# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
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

from glide import nudge as nudge_mod
from glide import operatorinput, pumpreminder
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
from glide.ptysession import screen_rows, set_winsize
from glide.quiet import QUIET_S, nudge_log, wanted_signal
from glide.runlog import log_text
from glide.signals import clean_mirror, find_console_signal, log_done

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
        self.last_key: tuple[int, int] = (-1, -1)
        self.last_log_size = -1
        self.last_change = time.time()
        self.last_console = time.time()
        self.next_nudge = self.last_change + QUIET_S
        self.plan = reminder or reminder_mod.default_plan()
        self.remind_sent = 0
        self.remind_total = 0
        self.resubmit_at: float | None = None
        self.resubmit_left = 0
        self.last_gate = ""
        self.last_hold = ""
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
        log_grew = log_size != state.last_log_size
        if grew:
            state.last_key = key
        if log_grew:
            # Only the run log counts as the agent making progress. The console
            # capture repaints on a TUI that is merely alive, so cancelling the
            # Enter retry on console growth would disable the retry on exactly the
            # CLIs that need it — the ones whose TUI echoes while swallowing the
            # Enter (opencode issue 20529).
            state.last_log_size = log_size
            state.resubmit_left = 0
            # Every other idle clock is the same channel, for the same reason.
            # A live TUI repaints its console forever — a spinner, an elapsed
            # timer, a blinking cursor — so treating console growth as activity
            # reset `last_change` on every poll. The 300-second quiet interval
            # was then never reached, the reminder never fired, and the audit
            # recorded only `too-early (0s quiet)` while a finished-but-silent
            # step sat there for hours. The measure of idleness is the absence
            # of run-log progress, not a still screen: only a run-log write
            # pushes the operator's recovery line out, refills the reminder
            # allowance, and refreshes the liveness marker a host watchdog
            # reads. `grew` above still tracks both channels, so auto-exit and
            # the console-mirror signal scan are unaffected.
            state.last_change = time.time()
            state.next_nudge = state.last_change + QUIET_S
            state.remind_sent = 0
            nudge_mod.touch_activity(state.log_path)
        mirror = clean_mirror(state.mirror)
        # The current screen, not the end of the stream, says whether a turn is
        # running: a full-screen program writes its status line at the start of
        # every frame. The screen is one window of rows, so a marker that
        # scrolled off the top does not count. A marker counts only while the
        # console still grows, so a frozen screen that shows one is a stall and
        # is still reported.
        now = time.time()
        alive = now - state.last_console < QUIET_S
        rows = screen_rows(master)
        busy = nudge_mod.screen_busy(state.mirror, alive=alive, rows=rows)
        # The run log and the console use different scanners, but each is the
        # same predicate the router applies to that channel, so a session the
        # engine would close is a session it can route.
        log_signal = log_done(log_text, state.when, state.nonce)
        # The run log is line-structured; the console is not. A TUI positions
        # each token with cursor escapes and rarely emits a newline, so the
        # run-log scanner cannot see a signal that reaches only the console.
        console_signal = (
            find_console_signal(state.mirror, state.when, state.nonce) is not None
        )
        done = log_signal or console_signal
        # The run log is the only progress channel, for a console-only signal
        # too. Waiting for the console to settle held a finished step open for
        # hours: a live TUI repaints forever, so "both channels settle" never
        # happened and the session never closed. Routing on the console is made
        # safe by the nonce the scan requires, not by a still screen.
        state.stable = poll_stable(done, log_grew, state.stable)
        returncode = proc.poll()
        if returncode is None and state.stable >= STABLE_POLLS:
            time.sleep(GRACE_S)
            terminate(proc)
            returncode = proc.poll()
        if returncode is not None:
            return
        pumpreminder.service(master, state, mirror, busy, log_size, done)
        if (
            returncode is None
            and not done
            and now >= state.next_nudge
            and not pumpreminder.hold_recovery(state, busy)
        ):
            nudge_log(state.log_path, wanted, state.nonce, now - state.last_change)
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
    # A recent operator keystroke marks the session attended, which holds the
    # idle reminder off until the grace window passes: a human who just typed owns
    # the input box, so the engine does not type over them. The hold expires, so
    # walking away does not silence the reminder for a whole run.
    #
    # Only bytes that look like typing arm it. A scripted Ctrl-C, or an escape
    # sequence from a terminal, is not someone at the keyboard, and on an
    # unattended host it must not postpone the reminder to a finished agent.
    if operatorinput.counts_as_operator(data):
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
    # The console grew, so the screen is alive. A busy marker on a screen that
    # stopped changing is a stall, and a stall must still be reported.
    state.last_console = time.time()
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


def read_state(log_path: Path) -> tuple[str, int]:
    """Read the run log and the size of exactly those bytes.

    The size comes from the bytes that were decoded, not from a second stat, so a
    size and a text can never describe different moments, which would make growth
    detection flap. The log is agent-written, so it is decoded lossily: one
    undecodable byte must not raise out of the forwarding loop and take the whole
    run down with it.

    Args:
        log_path: The step's run log.

    Returns:
        The log text, and its size in bytes or ``-1`` when it does not exist yet.
    """
    try:
        raw = log_path.read_bytes()
    except OSError:
        return "", -1
    return log_text(raw), len(raw)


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
    "maybe_submit",
    "pump",
    "read_state",
]
