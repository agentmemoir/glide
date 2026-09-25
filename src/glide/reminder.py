# Copyright 2026 Agent Memoir Developers (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The idle reminder: telling an agent to write its signal line.

A stage ends when the agent writes the final-line signal to its run log. An
agent that finished its work and forgot that line leaves the run hanging with
nothing to distinguish "still working" from "done, silent". The reminder types a
short nudge into the harness's own input so the agent can be told to write it.

It can never complete a step, and the safety rules here are what make that true
in the cases that would otherwise be dangerous:

* **The text is signal-safe.** It carries no nonce and no token ending in
  ``BLOCKED``, so the console-mirror scan can never read it as a completion.
* **It only reaches harnesses whose permissions are already auto-approved.** A
  CLI that might be waiting at a confirmation dialog is never typed into, because
  the nudge could answer the dialog.
* **A prompt-shaped console tail is skipped.** A false skip costs one nudge; a
  false send could answer a dialog. The pattern is deliberately narrow.
* **Any operator keystroke suppresses it.** A human at the keyboard is the
  intended handler, so the engine never types into their input.
* **It is rate-limited and audited.** A first nudge after the quiet interval, each
  later one twice as far out, capped per invocation, and recorded in a run-level
  sidecar — never in the run log the router scans.
"""

from __future__ import annotations

import contextlib
import os
import re
import sys
import time
from pathlib import Path
from typing import Any, Protocol

# Quiet time before the first reminder, then a doubling backoff.
IDLE_REMIND_S = 300.0
IDLE_REMIND_BACKOFF = 2.0
IDLE_REMIND_MAX = 3

# If the first Enter looks swallowed — no signal yet — press it once more. The
# existing auto-submit relies on the same tolerance.
IDLE_REMIND_RESUBMIT_S = 2.0

# The sidecar that records every delivered reminder.
REMINDER_LOG_NAME = "reminders.log"

# The nudge itself. It must stay signal-safe: no nonce, and no whitespace-
# separated token ending in BLOCKED, or the console-mirror scan could read it as
# a completion. `assert`-style tests below pin that.
IDLE_REMIND_TEXT = (
    "Pipeline reminder: if your task is finished, write the final signal line "
    "described in your task file as the last line of your run log now. If you "
    "are still working, ignore this message and continue."
)

# Console tails that look like an unanswered confirmation or input prompt. Only
# explicit yes/no and "press" shapes match: a narrow pattern means an ordinary
# line of prose is never mistaken for a dialog, at the cost of occasionally
# skipping a nudge that was safe to send.
PROMPT_TAIL_RE = (
    r"(?:\[[yYnN]/[yYnN]?\]|\([yYnN]/[yYnN]?\)|\b[yY]/[nN]\b|press (?:any key|enter))"
)


class ReminderPlan(Protocol):
    """The schedule keys a reminder decision reads.

    A protocol so a test can pass a compressed schedule without constructing the
    production one, and so the two can never drift on key names.
    """

    first_s: float
    backoff: float
    max: int
    resubmit_s: float
    text: str
    enabled: bool


def default_plan() -> dict[str, Any]:
    """Return the production reminder schedule.

    Returns:
        A fresh mapping, so a caller can compress it without mutating the
        defaults for anyone else.
    """
    return {
        "first_s": IDLE_REMIND_S,
        "backoff": IDLE_REMIND_BACKOFF,
        "max": IDLE_REMIND_MAX,
        "resubmit_s": IDLE_REMIND_RESUBMIT_S,
        "text": IDLE_REMIND_TEXT,
        "enabled": True,
    }


def reminder_due(
    now: float,
    quiet_since: float,
    sent: int,
    last_operator: float,
    plan: dict[str, Any],
    started: bool = True,
) -> bool:
    """Whether an agent-facing idle reminder is due.

    Pure scheduling, with no I/O, so every branch is directly testable: enough
    quiet, budget left, the reminder enabled for this harness, the agent's input
    exists, and the operator has not typed during this invocation.

    Args:
        now: Current time.
        quiet_since: When the run last produced output.
        sent: How many reminders have already been delivered.
        last_operator: When the operator last typed; ``0.0`` means never.
        plan: The schedule, from :func:`default_plan` or a test override.
        started: Whether the agent's input exists yet.

    Returns:
        Whether to deliver one now.
    """
    if not started or not plan.get("enabled", True) or sent >= plan["max"]:
        return False
    if last_operator:
        return False
    first = float(plan["first_s"])
    backoff = float(plan["backoff"])
    return bool(now - quiet_since >= first * (backoff**sent))


def looks_like_prompt(mirror: str) -> bool:
    """Whether the console tail looks like a prompt the reminder must not answer.

    Deliberately narrow: only explicit yes/no and "press" shapes match.

    Args:
        mirror: The cleaned console capture.

    Returns:
        Whether to skip the reminder this round.
    """
    lines = [line.strip() for line in (mirror or "").splitlines() if line.strip()]
    if not lines:
        return False
    return re.search(PROMPT_TAIL_RE, lines[-1], re.IGNORECASE) is not None


def deliver(master: int, text: str) -> bool:
    """Send one reminder to the harness's own input.

    This is the single seam a harness-native sender could replace — a server
    call, say — without touching the schedule or any safety rule. The pty write
    stays the fallback.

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
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    line = (
        f"{stamp} {Path(log_path).name}: reminder #{number} after "
        f"{int(quiet_s)}s quiet to agent input: {text}"
    )
    # Both writes are best-effort: a failed audit must never disturb a running
    # step, and neither may raise over the operator's terminal.
    with contextlib.suppress(Exception):
        print(f"glide: {line}", file=sys.stderr, flush=True)
    sidecar = Path(log_path).parent / REMINDER_LOG_NAME
    with contextlib.suppress(OSError), sidecar.open("a") as handle:
        handle.write(line + "\n")


def is_signal_safe(text: str) -> bool:
    """Whether some text can never be read as a completion signal.

    Used to prove the production nudge text is safe, and to check any text a
    future sender might substitute.

    Args:
        text: The candidate reminder text.

    Returns:
        True when no token ends in ``BLOCKED``.
    """
    return not any(token.endswith("BLOCKED") for token in text.split())


__all__ = [
    "IDLE_REMIND_BACKOFF",
    "IDLE_REMIND_MAX",
    "IDLE_REMIND_RESUBMIT_S",
    "IDLE_REMIND_S",
    "IDLE_REMIND_TEXT",
    "PROMPT_TAIL_RE",
    "REMINDER_LOG_NAME",
    "ReminderPlan",
    "default_plan",
    "deliver",
    "is_signal_safe",
    "looks_like_prompt",
    "reminder_due",
    "report",
]
