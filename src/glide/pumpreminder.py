# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Servicing the idle reminder from inside the pty forwarding loop.

Split out of :mod:`glide.ptypump` so both files stay inside the size ceiling,
and separated from :mod:`glide.reminder` because this is the half that *acts*:
the schedule there answers "is one due", this answers "what do we do about it".

The state it needs is described as a protocol rather than imported, because the
loop owns the state and importing it back would be a cycle.

## Does not own

The schedule — :mod:`glide.reminder`. Typing, Enter, and the audit trail —
:mod:`glide.nudge`. The loop and its poll cadence — :mod:`glide.ptypump`.
"""

from __future__ import annotations

import time
from typing import Any, Protocol

from glide import nudge as nudge_mod
from glide import reminder as reminder_mod


class PumpState(Protocol):
    """The slice of the forwarding loop's state this module reads and writes."""

    log_path: Any
    plan: dict[str, Any]
    last_change: float
    last_operator: float
    busy_since: float
    remind_sent: int
    remind_total: int
    last_gate: str
    last_hold: str
    hold_since: float
    resubmit_at: float | None
    resubmit_left: int


def service(
    master: int,
    state: PumpState,
    mirror: str,
    busy: bool,
    log_size: int,
    done: bool,
    quiet_s: float,
) -> None:
    """Deliver the idle reminder if it is due and safe.

    The whole body is best-effort inside a guard. An exception here would
    otherwise propagate out of the pty path and make the caller re-spawn the
    harness, turning a scheduling detail into a double run.

    Every outcome is audited, not only the deliveries. "No message appeared" is
    ambiguous until you know which gate stopped it, and a suppressed reminder is
    exactly the case nobody can diagnose from the outside.

    Args:
        master: The pty master file descriptor.
        state: The loop's carried state.
        mirror: The cleaned console mirror.
        busy: Whether the current screen shows work that is still happening.
        log_size: The run log's current size.
        done: Whether a signal is already visible.
        quiet_s: How long one quiet interval is, which bounds the busy hold.
    """
    try:
        _insist(master, state, done)
        busy_for = _busy_for(state, busy, time.time())
        if done or log_size <= 0:
            return None
        if reminder_mod.looks_like_prompt(mirror):
            return _audit_once(state, "prompt-shaped-tail")
        if busy and busy_for < quiet_s:
            # A console still showing turn markers belongs to an agent that is
            # mid-thought, and telling a working agent it may be finished is how
            # an unfinished step comes to look finished. The hold lasts one quiet
            # interval of continuous busy. After that the reminder follows its
            # schedule, so a screen that repaints forever cannot hold it for the
            # whole run (glide issue #89).
            return _audit_once(state, "busy-tail")
        now = time.time()
        due, gate, detail = reminder_mod.reminder_decision(
            now,
            state.last_change,
            state.remind_sent,
            state.last_operator,
            state.plan,
            started=True,
            total=state.remind_total,
        )
        if not due:
            return _audit_once(state, gate, detail)
        _deliver(master, state, now)
    except Exception:  # noqa: BLE001 - never abort the pty run
        pass


def hold_recovery(state: PumpState, busy: bool, quiet_s: float) -> bool:
    """Whether the quiet-interval recovery line must wait for the screen.

    The line asks for a decision, so it waits while the screen shows work.
    A line that did not appear is unreadable without a record, so the wait is
    written to the run's sidecar like every other gate.

    The wait has an age. A live TUI repaints its screen forever, so a busy
    marker never leaves it, and a wait without an age would hide a stall for as
    long as the program repaints. After one quiet interval of continuous busy
    the line is written anyway, and the wait is recorded as
    ``busy-screen-timeout``.

    Args:
        state: The loop's carried state.
        busy: Whether the current screen shows work that is still happening.
        quiet_s: How long one quiet interval is, so the wait can be aged.

    Returns:
        Whether the recovery line must wait.
    """
    # See glide.nudge.record: no engine line about a running step reaches the
    # terminal.
    if not busy:
        state.hold_since = 0.0
        state.last_hold = ""
        return False
    now = time.time()
    if state.hold_since == 0.0:
        state.hold_since = now
    if now - state.hold_since < quiet_s:
        if state.last_hold != "busy-screen":
            state.last_hold = "busy-screen"
            nudge_mod.decide(
                state.log_path, "busy-screen", "the current screen shows a busy marker"
            )
        return True
    if state.last_hold != "busy-screen-timeout":
        state.last_hold = "busy-screen-timeout"
        nudge_mod.decide(
            state.log_path,
            "busy-screen-timeout",
            f"the screen showed a busy marker for {int(now - state.hold_since)} s, "
            "so the engine could not confirm progress",
        )
    return False


def _busy_for(state: PumpState, busy: bool, now: float) -> float:
    """How long the screen has shown a busy marker without a break.

    Called on every poll, so the age is kept even on a poll that returns early.
    A live TUI repaints its screen forever, so the marker never leaves it, and a
    hold without an age would last for the whole run.

    Args:
        state: The loop's carried state.
        busy: Whether the current screen shows work that is still happening.
        now: Current time.

    Returns:
        Seconds of continuous busy, or ``0.0`` when the screen is not busy.
    """
    if not busy:
        state.busy_since = 0.0
        return 0.0
    if state.busy_since == 0.0:
        state.busy_since = now
    return now - state.busy_since


def _insist(master: int, state: PumpState, done: bool) -> None:
    """Press Enter again while the agent has made no logged progress.

    A TUI can accept the text and drop the Enter, and opencode issue 20529, closed
    as "not planned", is a TUI doing exactly that. Pressing Enter again is the only
    recovery available from outside the process, and it is safe: Enter on an empty
    input box does nothing.

    Only a *run log* write cancels the remaining attempts, because that is the
    agent making progress. Console repaints are not, and treating them as progress
    would disable the retry on exactly the CLIs that need it — the ones whose TUI
    echoes while it swallows the Enter. A visible signal cancels it too, since the
    step is then closing anyway.

    Args:
        master: The pty master file descriptor.
        state: The loop's carried state.
        done: Whether a signal is already visible.
    """
    if state.resubmit_at is None or time.time() < state.resubmit_at:
        return
    state.resubmit_at = None
    if done or state.resubmit_left <= 0 or not nudge_mod.submit(master):
        return
    state.resubmit_left -= 1
    nudge_mod.record(
        state.log_path, f"enter re-sent, {state.resubmit_left} attempt(s) left"
    )
    gap = float(state.plan.get("resubmit_s", 0))
    if gap and state.resubmit_left:
        state.resubmit_at = time.time() + gap


def _deliver(master: int, state: PumpState, now: float) -> None:
    """Type the reminder, press Enter, and schedule the retries.

    Args:
        master: The pty master file descriptor.
        state: The loop's carried state.
        now: Current time.
    """
    if not nudge_mod.deliver(master, state.plan["text"]):
        state.remind_sent = int(state.plan.get("max", 1))
        nudge_mod.decide(state.log_path, "delivery-failed")
        return
    state.remind_sent += 1
    state.remind_total += 1
    state.last_gate = ""
    gap = float(state.plan.get("resubmit_s", 0))
    state.resubmit_left = int(state.plan.get("submit_tries", 1)) - 1
    state.resubmit_at = now + gap if gap else None
    nudge_mod.report(
        state.log_path,
        state.remind_total,
        now - state.last_change,
        state.plan["text"],
    )


def _audit_once(state: PumpState, gate: str, detail: str = "") -> None:
    """Record a suppression once per distinct gate, not once per poll.

    The loop runs about once a second, so an unconditional audit would bury the
    handful of lines that matter under thousands of repeats.

    Args:
        state: The loop's carried state.
        gate: The gate that stopped the reminder.
        detail: Anything that makes this decision distinguishable.
    """
    if state.last_gate == gate:
        return
    state.last_gate = gate
    nudge_mod.decide(state.log_path, gate, detail)


__all__ = ["PumpState", "hold_recovery", "service"]
