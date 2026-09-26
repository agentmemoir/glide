# Copyright 2026 Agent Memoir Developers (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""What a scripted reminder case must show for it to hold.

Split out of :mod:`glide.nudgecheck` so that file stays inside the size ceiling.
Each function here judges one case from the observations the loop produced, and
they share the two rules that apply to every case rather than to one of them: a
suppressed reminder must not reach the operator's terminal, and a delivered one
must.

## Does not own

Running the loop and collecting the observations — :mod:`glide.nudgecheck`. The
schedule under test — :mod:`glide.reminder`. Typing and the audit trail —
:mod:`glide.nudge`.
"""

from __future__ import annotations

from typing import Any

# The text a suppression line carries. Matched against the operator's terminal
# because that is the regression this exists to catch: a gate line is evidence
# for a later question, not something the operator is being told now, and it used
# to be printed where it landed in the middle of the harness's own screen output.
SUPPRESSED = "reminder suppressed by"

# The text a delivered reminder carries, matched so a case also proves the
# capture works. Without it a case could pass with a broken or empty capture,
# which would make the suppression assertion above vacuous.
DELIVERED = "reminder #"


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

    Args:
        seen: The case's observations.

    Returns:
        Whether the case held.
    """
    return seen["typed"] == "REMINDER" and "enter re-sent" in _audit(seen)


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


def no_suppression_reached_the_terminal(seen: dict[str, Any]) -> bool:
    """No gate line reached the operator's terminal.

    Applies to every case, including the ones that deliver: a suppression is not
    actionable, and printing it put an answer to a question nobody asked in the
    middle of the agent's own text.

    Args:
        seen: The case's observations.

    Returns:
        Whether the case held.
    """
    return SUPPRESSED not in seen.get("stderr", "")


def a_delivery_reached_the_terminal(seen: dict[str, Any]) -> bool:
    """A delivered reminder is still visible to the operator.

    Paired with :func:`no_suppression_reached_the_terminal` on the delivering
    cases. The two together are what stops the suppression fix from being
    achieved by muting the whole engine: a case that shows the delivery line on
    the terminal proves the capture reads the stream the operator actually sees.

    Args:
        seen: The case's observations.

    Returns:
        Whether the case held.
    """
    return DELIVERED in seen.get("stderr", "")


__all__ = [
    "DELIVERED",
    "SUPPRESSED",
    "a_delivery_reached_the_terminal",
    "busy_tail_held",
    "enter_resent",
    "hold_then_delivery",
    "no_suppression_reached_the_terminal",
    "typed_and_submitted",
]
