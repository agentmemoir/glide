# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Running a harness attached, and closing it when the step is done.

A harness runs in the operator's own terminal, keeping the operator's stdin and
stderr, because the operator is watching it and approving anything that needs
approval. Its stdout is the engine's stderr rather than the engine's stdout: the
console is operator prose, and stdout carries one machine-readable payload that a
host script parses. The engine's only job on top of that is to notice the
completion signal and close the session on purpose, instead of leaving a TUI
idling forever.

**Auto-exit is gated on quiescence, not on the signal alone.** A stable counter
accumulates only while the log shows a signal *and* nothing is growing. Any
growth resets it to zero. Without that gate, a signal echoed mid-run followed by
more work would close the session on an agent that was still busy.

**The pty is a fallback, never a retry.** A pty *setup* failure falls back to a
plain spawn, because nothing has run yet. Any failure *after* the child started
fails the step instead of re-spawning: a second run of the same harness would
double-spend and race on the run directory.

**The console is captured as a second signal channel.** TUI output carries ANSI
escapes and carriage redraws, so it is cleaned before scanning. A signal that
only ever appeared on the console still routes, labelled as such, because the
agent did finish and the run should not hang on a channel mismatch.
"""

from __future__ import annotations

import contextlib
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from glide.errors import Fail
from glide.nudge import touch_activity
from glide.procgroup import KILL_SIGNAL, descendants, remaining, send, wait_gone
from glide.quiet import QUIET_S, nudge_log, wanted_signal
from glide.runlog import log_text, read_log
from glide.signals import log_done

# How often the attached session is polled for growth and for the signal.
POLL_S = 1.0

# Consecutive quiet polls showing a signal before the session is closed.
STABLE_POLLS = 2

# Grace after the signal lands, so the operator can read the on-screen summary
# before the session closes underneath them.
GRACE_S = 15.0

# Escalating shutdown budgets, in order.
TERM_S = 10.0
KILL_S = 5.0

# Only the tail of the console capture is scanned: the capture is unbounded and
# the signal can only be near its end.
TAIL_BYTES = 65536

# When the log stops growing with no signal, write the exact recovery line to
# the run's `reminders.log` so a forgotten signal never sits silent. There is
# no timeout: the step runs until it signals, and only the operator stops a
# step.
IDLE_NUDGE_S = 300.0

# TUI auto-submit: `opencode --prompt` pre-fills the input box but does not send
# it, so the engine presses Enter repeatedly until the stage starts. A single
# press is unreliable — the TUI is still loading for the first several seconds
# and swallows it.
SUBMIT_FIRST_S = 10.0
SUBMIT_RETRY_S = 5.0
SUBMIT_MAX_S = 120.0

# Terminal restore. Full-screen TUI harnesses enable mouse reporting on the
# operator's real terminal, forwarded through the pty. If the session closes
# before the harness disables it, scrolls keep arriving as escape sequences —
# numbers and characters printed on the terminal. Re-disabling after every
# attached run is harmless when it is already off.
_TERM_RESTORE = b"\x1b[?1000l\x1b[?1002l\x1b[?1003l\x1b[?1006l\x1b[?1015l\x1b[?25h"

# The suffix of the console capture beside a run log.
TUI_SUFFIX = ".tui.log"


class KillStep(Exception):
    """The operator interrupted the step with Ctrl-C.

    Carried out of the forwarding loop so the caller can tear the child down and
    convert it into the run's interrupted outcome.
    """


class PtyUnavailable(Exception):
    """The pty could not be set up, so a plain spawn is a safe fallback.

    Raised only *before* a child is spawned. Anything after that fails the step
    rather than re-spawning the harness.
    """


def poll_stable(done: bool, grew: bool, stable: int) -> int:
    """Advance the auto-exit stability counter.

    Any log or console growth resets it. Only a quiescent log showing a signal
    accumulates stability, so a mid-run signal echo followed by more work cannot
    close the session.

    Args:
        done: Whether a completion signal is currently visible.
        grew: Whether either channel grew since the last poll.
        stable: The current counter.

    Returns:
        The next counter value.
    """
    if grew:
        return 0
    return stable + 1 if done else 0


def terminate(proc: subprocess.Popen[bytes]) -> None:
    """Close a child session with escalating signals, and everything it started.

    Each signal goes to the harness, its process group and the descendants found
    when the close began. The signal is already durable in the run log, so even
    a hard kill loses nothing.

    Args:
        proc: The running child.
    """
    tree = descendants(proc.pid) if proc.poll() is None else []
    for sig, wait_s in (
        (signal.SIGINT, TERM_S),
        (signal.SIGTERM, KILL_S),
        (KILL_SIGNAL, KILL_S),
    ):
        if not remaining(proc, tree):
            return
        send(proc, sig, tree)
        wait_gone(proc, tree, wait_s)


def restore_terminal() -> None:
    """Disable mouse reporting and reshow the cursor, best-effort.

    The console is echoed to stderr, so the same stream is where the harness
    enabled mouse reporting and where it is turned back off. Writing it to the
    payload stream would send terminal escape bytes to whatever parses stdout.

    Returns:
        Nothing. Every failure is swallowed: this runs on the way out of every
        attached session and must never raise over the operator's terminal.
    """
    with contextlib.suppress(OSError, ValueError, AttributeError):
        if sys.stderr.isatty():
            sys.stderr.buffer.write(_TERM_RESTORE)
            sys.stderr.buffer.flush()


def poll_loop(
    proc: subprocess.Popen[bytes],
    log_path: Path,
    when: list[str] | None,
    nonce: str | None,
    mirror_size: Callable[[], int],
) -> None:
    """Poll an attached plain spawn until it exits or the signal is stable.

    Args:
        proc: The running child.
        log_path: The step's run log.
        when: The step's routing map keys, or ``None`` for an end step.
        nonce: The per-invocation token, or ``None``.
        mirror_size: Reports the console-capture size, ``0`` when there is none.

    Raises:
        KeyboardInterrupt: The operator interrupted; the child is torn down
            first so no half-driven process is left behind.
    """
    stable = 0
    last_key = (-1, -1)
    last_change = time.time()
    next_nudge = last_change + QUIET_S
    wanted = wanted_signal(when, nonce)
    try:
        while proc.poll() is None:
            time.sleep(POLL_S)
            try:
                current = log_path.stat().st_size
            except OSError:
                current = -1
            key = (current, mirror_size())
            grew = key != last_key
            if grew:
                last_key, last_change = key, time.time()
                next_nudge = last_change + QUIET_S
                touch_activity(log_path)
            try:
                done = log_done(log_text(log_path.read_bytes()), when, nonce)
            except OSError:
                done = False
            stable = poll_stable(done, grew, stable)
            if stable >= STABLE_POLLS:
                time.sleep(GRACE_S)
                terminate(proc)
            now = time.time()
            if proc.poll() is None and now >= next_nudge and not done:
                nudge_log(log_path, wanted, nonce, now - last_change)
                next_nudge = now + IDLE_NUDGE_S
    except KeyboardInterrupt:
        terminate(proc)
        raise


def run_plain(
    cmd: list[str],
    log_path: Path,
    when: list[str] | None,
    nonce: str | None,
    cwd: str | None,
    env: dict[str, str] | None,
) -> tuple[str, int, dict[str, Any]]:
    """Run a harness attached, with the console on stderr and no capture.

    The child keeps the operator's stdin and stderr and is given the engine's
    stderr as its stdout, so the agent's console reaches the operator without
    putting prose on the machine-readable stream. When stderr has no descriptor
    to give, the child inherits stdio instead.

    Args:
        cmd: The command to spawn.
        log_path: The step's run log.
        when: The step's routing map keys, or ``None`` for an end step.
        nonce: The per-invocation token, or ``None``.
        cwd: The working directory for the child.
        env: The child's environment, or ``None`` to inherit.

    Returns:
        The log text, the child's return code, and an info mapping.

    Raises:
        Fail: The binary is missing, or the agent never wrote a usable run log.
    """
    try:
        console = sys.stderr.fileno()
    except (AttributeError, OSError, ValueError):
        console = None
    try:
        proc = subprocess.Popen(  # noqa: S603 - argv list, no shell
            cmd, cwd=cwd, env=env, stdout=console
        )
    except FileNotFoundError as err:
        raise Fail(f"harness binary missing ({cmd[0]} not on PATH)") from err
    except OSError as err:
        raise Fail(f"harness {cmd[0]} could not start ({err})") from err
    poll_loop(proc, log_path, when, nonce, lambda: 0)
    if not log_path.is_file():
        # No log and no terminal is the common shape here: several harness CLIs
        # refuse to start without a TTY and exit before writing anything. The
        # bare "agent never wrote it" would send the operator looking for a stuck
        # agent instead of at the pipe they started the engine through.
        hint = ""
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            hint = (
                ". This step ran without a TTY, and some harness CLIs refuse to "
                "start in that mode. Start glide from a real terminal; do not "
                "pipe or redirect it"
            )
        raise Fail(f"run log missing: {log_path} (agent never wrote it){hint}")
    return (
        read_log(log_path),
        proc.returncode,
        {"tui_log": None, "mirror_signal": None},
    )


__all__ = [
    "GRACE_S",
    "QUIET_S",
    "KillStep",
    "PtyUnavailable",
    "POLL_S",
    "STABLE_POLLS",
    "SUBMIT_FIRST_S",
    "SUBMIT_MAX_S",
    "SUBMIT_RETRY_S",
    "TUI_SUFFIX",
    "poll_loop",
    "poll_stable",
    "restore_terminal",
    "run_plain",
    "terminate",
]
