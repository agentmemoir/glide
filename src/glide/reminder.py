# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The idle reminder's schedule: when an agent should be told to write its signal.

A stage ends when the agent writes the final-line signal to its run log. An
agent that finished its work and forgot that line leaves the run hanging with
nothing to distinguish "still working" from "done, silent". The reminder types a
short nudge into the harness's own input so the agent can be told to write it.

This module owns *when*. Typing it, insisting on it, and recording what happened
belong to :mod:`glide.nudge`.

## Does not own

Delivery, the audit trail, and the liveness marker — :mod:`glide.nudge`. The
recovery line written to the run's ``reminders.log`` — :mod:`glide.quiet`.

It can never complete a step, and the safety rules here are what make that true
in the cases that would otherwise be dangerous:

* **The text is signal-safe.** It carries no nonce and no token that reads as a
  blocked signal. The console scan ignores a blocked token, so this rule is defence
  in depth: it still holds if a future sender or scan reads the text another way.
* **It only reaches harnesses whose permissions are already auto-approved.** A
  CLI that might be waiting at a confirmation dialog is never typed into, because
  the nudge could answer the dialog.
* **A prompt-shaped console tail is skipped.** A false skip costs one nudge; a
  false send could answer a dialog. The pattern is deliberately narrow.
* **A recent operator keystroke suppresses it, briefly.** Someone who just typed
  owns the input box, so the engine waits ``OPERATOR_GRACE_S`` before typing over
  them. Only bytes that look like typing arm the hold — a scripted interrupt is
  not a person. The wait is bounded on purpose: a keypress during a multi-hour run
  used to silence the reminder for the rest of that run, which left a
  finished-but-silent agent looking like a stuck one.
* **It is rate-limited and audited.** A first nudge after the quiet interval, each
  later one twice as far out, capped per quiet period *and* per invocation, and
  every decision recorded in a run-level sidecar — never in the run log the router
  scans. The cap refills when the harness produces output again, so a long step
  cannot spend its whole allowance early and then sit silent for hours.
"""

from __future__ import annotations

import re
from typing import Any, Protocol

from glide.signals import is_blocked, signal_head

# Quiet time before the first reminder, then a doubling backoff.
IDLE_REMIND_S = 300.0
IDLE_REMIND_BACKOFF = 2.0

# Reminders allowed per uninterrupted quiet period. The budget refills whenever
# the harness produces output again, so a long step cannot spend its whole
# allowance in its first quiet moments and then sit silent for hours.
IDLE_REMIND_MAX = 3

# A ceiling on reminders per invocation, so a harness that keeps chattering
# between quiet periods cannot be typed at indefinitely.
IDLE_REMIND_TOTAL_MAX = 12

# If the first Enter looks swallowed — no signal yet — press it again. A TUI can
# accept the text and drop the Enter (opencode issue 20529, closed as not
# planned), and a second Enter is the only recovery available from outside the
# process. The existing auto-submit relies on the same tolerance.
IDLE_REMIND_RESUBMIT_S = 2.0

# How many extra Enters a reminder may re-send while the console stays flat.
IDLE_REMIND_SUBMIT_TRIES = 3

# How long a reminder waits after the operator last typed. This is a judgement
# call with a real cost either way, and the audit is what makes it survivable:
# too short and the reminder submits a half-typed human message, too long and a
# finished agent sits silent. 60 s covers reading the message and deciding, and
# every hold is recorded so a surprise is visible in reminders.log rather than
# mysterious. Overridable per plan, and measured by nudgecheck. Only bytes that
# look like typing arm the hold — see :mod:`glide.operatorinput`.
OPERATOR_GRACE_S = 60.0

# The sidecar that records every delivered reminder.
REMINDER_LOG_NAME = "reminders.log"

# The nudge itself. It must stay signal-safe: no nonce, and no whitespace-
# separated blocked token. The console scan ignores a blocked token,
# so this is defence in depth; `assert`-style tests below pin that.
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
    total_max: int
    resubmit_s: float
    submit_tries: int
    operator_grace_s: float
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
        "total_max": IDLE_REMIND_TOTAL_MAX,
        "resubmit_s": IDLE_REMIND_RESUBMIT_S,
        "submit_tries": IDLE_REMIND_SUBMIT_TRIES,
        "operator_grace_s": OPERATOR_GRACE_S,
        "text": IDLE_REMIND_TEXT,
        "enabled": True,
    }


#: The positional arguments :func:`reminder_decision` accepts, in order. Named so
#: that a caller passing them as a tuple — a parametrised gate table, say — can
#: type the tuple instead of leaving every element unknown to a checker. Rows
#: are shorter than the full parameter list wherever the trailing optionals
#: keep their defaults, which is why this is a union rather than one tuple.
ReminderArgs = (
    tuple[float, float, int, float, dict[str, Any]]
    | tuple[float, float, int, float, dict[str, Any], bool, int]
)


def reminder_decision(
    now: float,
    quiet_since: float,
    sent: int,
    last_operator: float,
    plan: dict[str, Any],
    started: bool = True,
    total: int = 0,
) -> tuple[bool, str, str]:
    """Decide whether a reminder is due, and name the gate if it is not.

    Returning the gate rather than a bare ``False`` is what makes the suppressed
    case explainable. "No message appeared" otherwise has five possible answers
    and no way to tell them apart from the outside.

    Pure scheduling, with no I/O, so every branch is directly testable.

    Args:
        now: Current time.
        quiet_since: When the run last produced output.
        sent: How many reminders were delivered in this quiet period.
        last_operator: When the operator last typed; ``0.0`` means never.
        plan: The schedule, from :func:`default_plan` or a test override.
        started: Whether the agent's input exists yet.
        total: How many reminders were delivered in this whole invocation.

    Returns:
        Whether one is due, the gate name (``"-"`` when due), and a detail string.
    """
    if not started:
        return False, "no-input", "harness has not started"
    if not plan.get("enabled", True):
        return False, "disabled", "cli may prompt the operator"
    grace = float(plan.get("operator_grace_s", OPERATOR_GRACE_S))
    if last_operator and now - last_operator < grace:
        left = grace - (now - last_operator)
        return False, "operator-hold", f"{int(left)}s of grace left"
    if total >= int(plan.get("total_max", IDLE_REMIND_TOTAL_MAX)):
        return False, "invocation-cap", f"{total} sent"
    if sent >= int(plan.get("max", IDLE_REMIND_MAX)):
        return False, "quiet-period-cap", f"{sent} sent this quiet period"
    first = float(plan["first_s"])
    backoff = float(plan["backoff"])
    if now - quiet_since < first * (backoff**sent):
        return False, "too-early", f"{int(now - quiet_since)}s quiet"
    return True, "-", ""


def reminder_due(
    now: float,
    quiet_since: float,
    sent: int,
    last_operator: float,
    plan: dict[str, Any],
    started: bool = True,
    total: int = 0,
) -> bool:
    """Whether an agent-facing idle reminder is due.

    Args:
        now: Current time.
        quiet_since: When the run last produced output.
        sent: How many reminders were delivered in this quiet period.
        last_operator: When the operator last typed; ``0.0`` means never.
        plan: The schedule, from :func:`default_plan` or a test override.
        started: Whether the agent's input exists yet.
        total: How many reminders were delivered in this whole invocation.

    Returns:
        Whether to deliver one now. Use :func:`reminder_decision` when the reason
        matters, because this discards it.
    """
    return reminder_decision(
        now, quiet_since, sent, last_operator, plan, started, total
    )[0]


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


def is_signal_safe(text: str) -> bool:
    """Whether some text can never be read as a completion signal.

    Used to prove the production nudge text is safe, and to check any text a
    future sender might substitute. The console scan ignores a blocked token, so
    this is defence in depth rather than the only guard.

    Args:
        text: The candidate reminder text.

    Returns:
        True when no token reads as a blocked signal.
    """
    return not any(is_blocked(signal_head(token)) for token in text.split())


__all__ = [
    "IDLE_REMIND_BACKOFF",
    "IDLE_REMIND_MAX",
    "IDLE_REMIND_RESUBMIT_S",
    "IDLE_REMIND_S",
    "IDLE_REMIND_SUBMIT_TRIES",
    "IDLE_REMIND_TEXT",
    "IDLE_REMIND_TOTAL_MAX",
    "OPERATOR_GRACE_S",
    "PROMPT_TAIL_RE",
    "REMINDER_LOG_NAME",
    "ReminderArgs",
    "ReminderPlan",
    "default_plan",
    "is_signal_safe",
    "looks_like_prompt",
    "reminder_decision",
    "reminder_due",
]
