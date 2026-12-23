# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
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
  instead of from reading code. Every line about a running step goes to that
  file only, and never to the terminal: a coding agent's program owns that
  terminal, and a plain line painted over its screen cannot be read or selected.
* **Publish liveness separately from engine chatter.** A host watchdog measuring
  "did anything get written" is defeated by the engine's own recovery lines,
  which keep arriving forever while an agent is stuck. :func:`touch_activity`
  touches one marker, and only when the harness genuinely produced output, so a
  watchdog can measure the agent instead of the engine.

## Does not own

The *schedule* — when a reminder is due — which is :mod:`glide.reminder`. The
recovery line written to the run's ``reminders.log``, which is :mod:`glide.quiet`.
The timing loop that decides when to press Enter again, which is :mod:`glide.ptypump`.
"""

from __future__ import annotations

import contextlib
import os
import re
import tempfile
import time
from pathlib import Path

from glide.nofollow import nofollow
from glide.reminder import REMINDER_LOG_NAME
from glide.signals import clean_mirror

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

# The escapes that begin a new frame on a screen: an erase of the display, and a
# cursor-home. A cursor moved anywhere else is a partial redraw, not a new
# screen, so it does not start a frame.
_FRAME_RESET_RE = re.compile(rb"\x1b\[[0-9]*[23]J|\x1b\[(?:[01];[01])?H")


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
    handle_fd, temp_name = tempfile.mkstemp(
        dir=target.parent, prefix=f".{target.name}."
    )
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


# The current screen is read, not the end of the stream: a full-screen program
# repaints the whole screen, so its status line is written at the start of each
# frame and never reaches the end. A busy marker counts only while the console
# still grows: a frozen screen that shows one is a stall, and must be reported.
def current_screen(capture: bytes | bytearray | str) -> str | None:
    """The text of the screen that is on the terminal right now.

    Args:
        capture: The raw console capture.

    Returns:
        The text after the last clear-screen or cursor-home escape, or ``None``
        when the console never repainted.
    """
    raw = (
        capture.encode("utf-8", "replace")
        if isinstance(capture, str)
        else bytes(capture)
    )
    resets = list(_FRAME_RESET_RE.finditer(raw))
    if not resets:
        return None
    return clean_mirror(raw[resets[-1].end() :])


def screen_busy(capture: bytes | bytearray | str, *, alive: bool, rows: int) -> bool:
    """Whether the current screen shows a turn in progress.

    Args:
        capture: The raw console capture.
        alive: Whether the console is still growing. A busy marker on a screen
            that stopped changing is a stall, not work, so it does not count.
        rows: How many rows the screen has, as the pty reports them. ``0`` means
            the pty did not say, and the frame's own line count is the bound.

    Returns:
        Whether the screen shows work that is still happening.
    """
    if not alive:
        return False
    frame = current_screen(capture)
    if frame is None:
        # A console that never repainted is line-oriented, so its last three
        # lines are its screen.
        return looks_busy(clean_mirror(capture))
    return _BUSY_RE.search(_screen_window(frame, rows)) is not None


def _screen_window(frame: str, rows: int) -> str:
    """The part of a frame that is on the screen.

    A screen is ``rows`` lines tall, and the rows come from the pty, so this is
    a real bound and not a guess. A program that homes the cursor once and then
    patches cells leaves every row it ever drew in the frame, so a marker that
    scrolled off the top is still in that text. Reading only the last ``rows``
    lines is what keeps such a stale marker from silencing the reminder and
    the recovery line, which are the only way back from a stall.

    When the pty did not say how tall the screen is, the frame's own line count
    is the bound, because a frame a program drew is a screen.

    Args:
        frame: The text after the last repaint.
        rows: The number of rows the screen has, or ``0`` when unknown.

    Returns:
        The last screen of the frame.
    """
    lines = frame.splitlines()
    limit = rows if rows > 0 else len(lines)
    if len(lines) <= limit:
        return frame
    return "\n".join(lines[-limit:])


# The agent's full-screen program owns this terminal. A plain write from here
# lands in the middle of that screen, cannot be selected with the mouse, and
# stays there until the agent repaints, so a person reads it as part of the
# agent's own text. Every engine line about a running step belongs in the run's
# `reminders.log`, never on this terminal. See glide issue #70.
def record(log_path: Path, what: str) -> None:
    """Append one audit line for this run.

    Goes to the sidecar only, never to stderr and never to the run log: the run
    log is what the router scans for a completion signal, and the terminal
    belongs to the agent's own program.

    Args:
        log_path: The step's run log.
        what: The line to record.
    """
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    line = f"{stamp} {Path(log_path).name}: {what}"
    sidecar = Path(log_path).parent / REMINDER_LOG_NAME
    with (
        contextlib.suppress(OSError),
        open(sidecar, "a", opener=nofollow) as handle,
    ):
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
    record(log_path, line)


def report(log_path: Path, number: int, quiet_s: float, text: str) -> None:
    """Audit one delivered reminder.

    Best-effort throughout: a failed report must never disturb a running step.
    The text goes to a run-level sidecar and **never** to the run log, because
    the run log is what the router scans for a completion signal.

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
    "current_screen",
    "decide",
    "deliver",
    "looks_busy",
    "record",
    "report",
    "screen_busy",
    "submit",
    "touch_activity",
]
