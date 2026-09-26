# Copyright 2026 Agent Memoir Developers (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Delivering the idle reminder, and leaving evidence that it happened.

Three jobs, all about the reminder rather than about its schedule:

* **Deliver it, then insist.** A coding-agent TUI does not reliably submit a
  prompt typed into it while the agent is idle. opencode issue 20529, closed as
  "not planned", is exactly that: the text appears accepted and is never sent
  until the CLI restarts. So typing and pressing Enter are separate acts, and
  :func:`submit` exists so the caller can press Enter again while the console
  stays flat. Repeating Enter is safe: on an empty input box it does nothing.
* **Record every decision, not only the deliveries.** A reminder that was
  suppressed is the interesting one, because "no message appeared" is ambiguous
  until you know which gate stopped it. :func:`decide` writes the gate's name to
  the run-level ``reminders.log``, so the next incident is answerable from a file
  instead of from reading code. A suppression goes to that file only: it is
  evidence for a later question, and the operator cannot act on it, so printing
  it would only put an unanswered question's answer on their screen.
* **Publish liveness separately from engine chatter.** A host watchdog measuring
  "did anything get written" is defeated by the engine's own recovery lines,
  which keep arriving forever while an agent is stuck. :func:`touch_activity`
  touches one marker, and only when the harness genuinely produced output, so a
  watchdog can measure the agent instead of the engine.

## Does not own

The *schedule* — when a reminder is due — which is :mod:`glide.reminder`. The
recovery line printed for the operator, which is :mod:`glide.quiet`. The timing
loop that decides when to press Enter again, which is :mod:`glide.ptypump`.
"""

from __future__ import annotations

import contextlib
import os
import re
import sys
import tempfile
import time
from pathlib import Path

from glide.reminder import REMINDER_LOG_NAME

# The marker whose mtime means "the harness produced output". A host watchdog
# stats this rather than the session log, which the engine itself keeps writing.
ACTIVITY_NAME = "activity"

# Console tails that mean a turn is in progress. A false match costs one
# reminder. A false non-match types a completion-shaped instruction into a live
# turn, which can make an unfinished step look finished, so the pattern leans
# towards matching.
BUSY_TAIL_RE = (
    r"(?:\(esc to interrupt\)|esc to interrupt|thinking|streaming|tool call"
    r"|\breading\b|\bwriting\b|\bgenerating\b)"
)

_BUSY_RE = re.compile(BUSY_TAIL_RE, re.IGNORECASE)


def _replace_atomically(target: Path, text: str) -> None:
    """Write ``text`` to ``target`` so a concurrent reader never sees half of it.

    :meth:`Path.write_text` truncates before it writes, so a reader that
    arrives in between sees an empty or short file. That reader is not
    hypothetical: a host watchdog stats the marker, and a tool that snapshots
    the run directory reads its contents, several times a second. A reader
    that gets a short read treats the file as corrupt, which is how a
    perfectly healthy run directory ends up reported as broken.

    A same-directory temporary file plus :func:`os.replace` is atomic on POSIX,
    so a reader sees either the previous content or the new content and never
    a partial write. The temporary name is dot-prefixed, which is the
    conventional way to keep a scratch file out of listings and out of the
    usual ignore rules, and it is removed on every failure path.
    """
    handle_fd, temp_name = tempfile.mkstemp(dir=target.parent,
                                            prefix=f".{target.name}.")
    scratch = Path(temp_name)
    try:
        with os.fdopen(handle_fd, "w") as handle:
            handle.write(text)
        scratch.replace(target)
    except BaseException:
        with contextlib.suppress(OSError):
            scratch.unlink()
        raise


def touch_activity(log_path: Path) -> None:
    """Record that the harness produced output.

    Best-effort throughout: a watchdog marker that cannot be written must never
    disturb a running step. The write is atomic, because the marker's readers
    are running while the step is, and a truncated marker reads as corruption
    to them.

    Args:
        log_path: The step's run log, used to find the run directory.
    """
    with contextlib.suppress(OSError):
        marker = Path(log_path).parent / ACTIVITY_NAME
        _replace_atomically(marker, f"harness output at {time.time():.0f}\n")


def submit(master: int) -> bool:
    """Press Enter on the harness's input.

    Separate from :func:`deliver`, because a TUI can accept the text and drop the
    Enter. Safe to call repeatedly: Enter on an empty input box does nothing.

    Args:
        master: The pty master file descriptor.

    Returns:
        Whether the byte was written.
    """
    try:
        os.write(master, b"\r")
    except OSError:
        return False
    return True


def deliver(master: int, text: str) -> bool:
    """Type the reminder and press Enter once.

    Args:
        master: The pty master file descriptor.
        text: The reminder text.

    Returns:
        Whether the bytes were written.
    """
    try:
        os.write(master, text.encode() + b"\r")
    except OSError:
        return False
    return True


def looks_busy(mirror: str) -> bool:
    """Whether the console tail suggests a turn is still running.

    Args:
        mirror: The cleaned console mirror.

    Returns:
        Whether the tail looks like work in progress.
    """
    lines = [line.strip() for line in (mirror or "").splitlines() if line.strip()]
    if not lines:
        return False
    return _BUSY_RE.search(" ".join(lines[-3:])) is not None


def record(log_path: Path, what: str, *, visible: bool = True) -> None:
    """Append one audit line for this run.

    Goes to the sidecar and, for a line the operator can act on, to stderr. Never
    to the run log: the run log is what the router scans for a completion signal.

    Args:
        log_path: The step's run log.
        what: The line to record.
        visible: Whether to also print it to stderr. False for the lines that
            describe something the engine did *not* do, which are evidence rather
            than news — see :func:`decide`.
    """
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    line = f"{stamp} {Path(log_path).name}: {what}"
    if visible:
        with contextlib.suppress(Exception):
            print(f"glide: {line}", file=sys.stderr, flush=True)
    sidecar = Path(log_path).parent / REMINDER_LOG_NAME
    with contextlib.suppress(OSError), sidecar.open("a") as handle:
        handle.write(line + "\n")


def decide(log_path: Path, gate: str, detail: str = "") -> None:
    """Record why a reminder was not sent.

    Sidecar only, never stderr. A suppression is evidence for a later question,
    not something the operator is being told now, and the operator cannot act on
    it: nothing is asked of them and no response changes what the engine does
    next. Printing it put an answer to a question nobody asked in the middle of
    the harness's own screen output, interleaved by position with the agent's
    text and therefore readable as part of it. The line belongs where a
    suppressed reminder has always been answerable from — the run's
    ``reminders.log``.

    Args:
        log_path: The step's run log, used to find the run directory.
        gate: The gate that stopped the reminder.
        detail: Anything that makes this decision distinguishable.
    """
    line = f"reminder suppressed by {gate}"
    if detail:
        line += f" ({detail})"
    record(log_path, line, visible=False)


def report(log_path: Path, number: int, quiet_s: float, text: str) -> None:
    """Audit one delivered reminder.

    Best-effort throughout: a failed report must never disturb a running step.
    The text goes to a run-level sidecar and to stderr, and **never** to the run
    log, because the run log is what the router scans for a completion signal.

    Args:
        log_path: The step's run log, used to find the run directory and name.
        number: Which reminder this is, counting from 1.
        quiet_s: How long the step had been quiet.
        text: The reminder text that was delivered.
    """
    record(
        log_path,
        f"reminder #{number} after {int(quiet_s)}s quiet to agent input: {text}",
    )


__all__ = [
    "ACTIVITY_NAME",
    "BUSY_TAIL_RE",
    "decide",
    "deliver",
    "looks_busy",
    "record",
    "report",
    "submit",
    "touch_activity",
]
