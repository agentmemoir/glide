# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The scripted cases the reminder check runs.

Split out of :mod:`glide.nudgecheck` so that file stays inside the size ceiling.
A case is a fake TUI, a compressed schedule, and a verdict. The loop that runs
it is in :mod:`glide.nudgecheck`, and the verdicts are in
:mod:`glide.nudgeexpect`.

## Does not own

Running the loop and collecting the observations — :mod:`glide.nudgecheck`. The
verdicts themselves — :mod:`glide.nudgeexpect`. The fake TUI —
:mod:`glide.faketui`.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from glide import nudgeexpect

# The nonce every case's signal must carry, pinned so the cases are reproducible.
NONCE = "a1b2c3d4"

# A signal word no real stage declares, so a case can never route anywhere.
SIGNAL = "NUDGE_DONE"

# A schedule compressed enough to run in seconds. `submit_tries` above 1 is what
# exercises the re-sent Enter.
FAST: dict[str, Any] = {
    "first_s": 0.4,
    "backoff": 1.0,
    "max": 2,
    "total_max": 8,
    "resubmit_s": 0.3,
    "submit_tries": 3,
    "operator_grace_s": 0.0,
    "text": "REMINDER",
    "enabled": True,
}

# The schedule for the case that measures the re-sent Enter. One reminder is
# due, so the case judges the retry and not a second delivery.
ENTER_RETRY: dict[str, Any] = {**FAST, "max": 1}

# A ceiling on any case. A reminder that never arrives is a failure, not a hang.
MAX_ELAPSED_S = 12.0


@dataclass(frozen=True, slots=True)
class Case:
    """One scripted case: a fake TUI, a compressed plan, and a verdict.

    The loop is judged on what the fake TUI received, not on the session closing.
    The engine deliberately holds a signalled session open for ``GRACE_S`` so the
    screen can still be read, so waiting for the exit would test the grace
    timer instead of the reminder.

    Attributes:
        name: The case name.
        expect: What the observations must show for the case to hold.
        plan: The reminder schedule override.
        banner: Text the fake TUI shows as a turn marker.
        frame: Whether the fake TUI paints a full-screen frame instead of
            appending a line. The engine reads the current screen, so a status
            line at the top of a frame is only found by the screen read.
        need: How many Enters the fake TUI requires to count a submission.
        operator: Bytes typed into the pty's input side first.
        wait_s: How long to let the loop run before judging.
        delivered: Whether this case expects a reminder to be delivered, which is
            what makes its delivery line's presence in the run's ``reminders.log``
            required rather than optional.
    """

    name: str
    expect: Callable[[dict[str, Any]], bool]
    plan: dict[str, Any] = field(default_factory=lambda: dict(FAST))
    banner: str = ""
    frame: bool = False
    need: int = 1
    operator: bytes = b""
    wait_s: float = 6.0
    delivered: bool = True

    def holds(self, seen: dict[str, Any]) -> bool:
        """Judge the case, including the rules that apply to every case.

        The shared rules are here rather than in each expectation so that a new
        case cannot forget them. No engine line about a running step may reach
        the terminal the agent's program owns, and a case that delivered must
        show the delivery in the run's ``reminders.log``, so the fix cannot be
        reintroduced by muting the engine or by making the capture vacuous.

        Args:
            seen: The case's observations.

        Returns:
            Whether the case held.
        """
        if not nudgeexpect.no_engine_line_reached_the_terminal(seen):
            return False
        if self.delivered and not nudgeexpect.the_delivery_is_in_the_log_file(seen):
            return False
        return self.expect(seen)


def cases() -> list[Case]:
    """Build every case.

    Returns:
        The cases, in run order.
    """
    return [
        Case("typed-and-submitted", nudgeexpect.typed_and_submitted),
        Case(
            "enter-resent-when-swallowed",
            nudgeexpect.enter_resent,
            plan=ENTER_RETRY,
            need=2,
        ),
        Case(
            "operator-hold-expires",
            nudgeexpect.hold_then_delivery,
            plan={**FAST, "operator_grace_s": 2.0},
            operator=b"x",
        ),
        # The tail case: the fake TUI appends a line, so the marker is in the
        # last three lines of the console and the tail read finds it.
        Case(
            "busy-tail-suppresses",
            nudgeexpect.busy_tail_held,
            banner="working (esc to interrupt)",
            wait_s=3.0,
            delivered=False,
        ),
        # The screen case: the fake TUI paints a full-screen frame, so the
        # marker is at the top of it and only the screen read finds it. A read
        # that fell back to the tail would call the agent idle and type the
        # reminder into it.
        Case(
            "busy-frame-suppresses",
            nudgeexpect.busy_tail_held,
            banner="working (esc to interrupt)",
            frame=True,
            wait_s=3.0,
            delivered=False,
        ),
    ]


__all__ = ["ENTER_RETRY", "FAST", "MAX_ELAPSED_S", "NONCE", "SIGNAL", "Case", "cases"]
