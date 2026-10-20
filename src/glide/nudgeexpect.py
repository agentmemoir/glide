# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""What a scripted reminder case must show for it to hold.

Split out of :mod:`glide.nudgecheck` so that file stays inside the size ceiling.
Each function here judges one case from the observations the loop produced, and
they share the two rules that apply to every case rather than to one of them: no
engine line about a running step may reach the terminal, and a delivered one must
be in the run's ``reminders.log``.

## Does not own

Running the loop and collecting the observations — :mod:`glide.nudgecheck`. The
cases themselves — :mod:`glide.nudgecase`. The schedule under test —
:mod:`glide.reminder`. Typing and the audit trail — :mod:`glide.nudge`.
"""

from __future__ import annotations

from typing import Any

# The text each engine line carries. Matched against the terminal because that
# is the regression this exists to catch: a line the engine wrote landed in the
# middle of the agent's own screen, where it could not be read or selected, and
# it disappeared only when the agent repainted.
SUPPRESSED = "reminder suppressed by"
DELIVERED = "reminder #"
RESENT = "enter re-sent"
RECOVERY = "still no completion signal"

# Every line the engine writes about a running step, so a case can say that none
# of them reached the terminal the agent's program owns.
ENGINE_LINES = (SUPPRESSED, DELIVERED, RESENT, RECOVERY)


def _audit(seen: dict[str, Any]) -> str:
    """The case's audit lines, joined for matching.

    Args:
        seen: The case's observations.

    Returns:
        Every audit line as one string.
    """
    return " | ".join(seen["audit"])


def typed_and_submitted(seen: dict[str, Any]) -> bool:
    """The reminder is typed and the first Enter is enough.

    Args:
        seen: The case's observations.

    Returns:
        Whether the case held.
    """
    return seen["typed"] == "REMINDER" and DELIVERED in _audit(seen)


def enter_resent(seen: dict[str, Any]) -> bool:
    """The TUI drops the first Enter and the engine sends another.

    Without the retry this case cannot pass, which is the point: it is the only
    case that distinguishes "the text was typed" from "the message was delivered".
    The verdict also counts the delivery lines, so a second reminder cannot stand
    in for the retry.

    Args:
        seen: The case's observations.

    Returns:
        Whether the case held.
    """
    audit = _audit(seen)
    return (
        seen["typed"] == "REMINDER"
        and audit.count(DELIVERED) == 1
        and audit.count(RESENT) == 1
    )


def hold_then_delivery(seen: dict[str, Any]) -> bool:
    """A recent keystroke holds the reminder, and the hold expires.

    Args:
        seen: The case's observations.

    Returns:
        Whether the case held.
    """
    audit = _audit(seen)
    return "operator-hold" in audit and DELIVERED in audit


def busy_tail_held(seen: dict[str, Any]) -> bool:
    """A console still showing turn markers is never typed into.

    Args:
        seen: The case's observations.

    Returns:
        Whether the case held.
    """
    return seen["typed"] == "" and "busy-tail" in _audit(seen)


def no_engine_line_reached_the_terminal(seen: dict[str, Any]) -> bool:
    """No engine line about a running step reached the terminal.

    Applies to every case, including the ones that deliver. The agent's own
    program owns that terminal, and a plain line painted over its screen cannot
    be read or selected, so every line the engine writes about a running step
    belongs in the run's ``reminders.log`` instead.

    Args:
        seen: The case's observations.

    Returns:
        Whether the case held.
    """
    stderr = seen.get("stderr", "")
    return not any(marker in stderr for marker in ENGINE_LINES)


def the_delivery_is_in_the_log_file(seen: dict[str, Any]) -> bool:
    """A delivered reminder is recorded in the run's ``reminders.log``.

    Paired with :func:`no_engine_line_reached_the_terminal` on the delivering
    cases. The two together are what stops the fix from being achieved by
    muting the whole engine: a case that shows the delivery line in the run's
    own ``reminders.log`` proves the capture reads the trail the engine writes.

    Args:
        seen: The case's observations.

    Returns:
        Whether the case held.
    """
    return DELIVERED in _audit(seen)


__all__ = [
    "DELIVERED",
    "ENGINE_LINES",
    "SUPPRESSED",
    "busy_tail_held",
    "enter_resent",
    "hold_then_delivery",
    "no_engine_line_reached_the_terminal",
    "the_delivery_is_in_the_log_file",
    "typed_and_submitted",
]
