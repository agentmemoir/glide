# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Telling the operator that a step has gone quiet.

A step runs until it signals; there is no timeout, because only the operator
stops a step. But silence is ambiguous — "still working" and "finished and never
wrote the signal" look the same from outside — so a step that has produced
nothing for a while gets one line in the run's ``reminders.log``.

The line carries the **exact** command to run, not a description of it. An
operator who has to reconstruct the quoting will get it wrong, and a wrong signal
line is worse than none: it routes a step the agent may not have finished.

That last clause is the reason this line now leads with a liveness check rather
than with the command. A silent screen is not evidence of a finished agent: a
coding-agent TUI can sit through a long thinking block emitting nothing at all
(opencode issue 25094 documents exactly that, with no progress indicator), and
writing the signal then fabricates a completion the system never observed. The
command is still written verbatim, because a correct command the operator has
been warned about is more useful than a warning with no command.
"""

from __future__ import annotations

from pathlib import Path

from glide.nudge import record

# How long a step may produce nothing before the recovery line is printed.
QUIET_S = 300.0

# The check that must come first, and why. Kept next to the command it guards so
# the two cannot drift apart.
LIVENESS_HINT = (
    "First confirm the agent is idle and not mid-turn: read the console capture "
    "size twice, 30 s apart, and continue only if it did not grow. A silent "
    "screen is also what a long thinking block looks like."
)


def wanted_signal(when: list[str] | None, nonce: str | None) -> str:
    """Describe the signal the engine is waiting for.

    Args:
        when: The step's routing map keys, or ``None`` for an end step.
        nonce: The per-invocation token, or ``None``.

    Returns:
        A human-readable description.
    """
    text = (
        "one of " + "/".join(when) if when else "a *_DONE/*_APPROVED/*_REJECTED signal"
    )
    return text + (f" carrying nonce {nonce}" if nonce else "")


# The agent's full-screen program owns this terminal. A plain write from here
# lands in the middle of that screen, cannot be selected with the mouse, and
# stays there until the agent repaints, so a person reads it as part of the
# agent's own text. Every engine line about a running step belongs in the run's
# `reminders.log`, never on this terminal. See glide issue #70.
def nudge_log(
    log_path: Path,
    wanted: str,
    nonce: str | None,
    idle_s: float = 0.0,
    busy_s: float = 0.0,
) -> None:
    """Write the exact recovery line for a quiet step.

    Args:
        log_path: The step's run log.
        wanted: A description of the awaited signal.
        nonce: The per-invocation token, or ``None``.
        idle_s: How long the step has produced nothing, so the operator can see
            the figure rather than infer it.
        busy_s: How long the screen showed a busy marker, when the line was
            written after the busy hold ran out. The line then names the gap:
            the engine could not confirm progress, and it says so.
    """
    suffix = f" {nonce}" if nonce else ""
    quiet = f" Nothing new for {int(idle_s)} s." if idle_s else ""
    busy = (
        f" The screen showed a busy marker and kept changing for {int(busy_s)} s, "
        "so the engine could not confirm progress."
        if busy_s
        else ""
    )
    record(
        log_path,
        f"still no completion signal ({wanted}) in {log_path} after "
        f"{int(QUIET_S)} s with no progress in the run log. The agent's state is "
        f"unknown.{quiet}{busy} {LIVENESS_HINT} If the agent says it is done, "
        f"tell it to run: printf '%s\\n' '<SIGNAL>{suffix}' >> {log_path}",
    )


__all__ = ["LIVENESS_HINT", "QUIET_S", "nudge_log", "wanted_signal"]
