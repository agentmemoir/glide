# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Deciding where a signalled step routes.

Five outcomes, and they are checked in a fixed order so the result never depends
on which rule happened to be tested first:

1. **Blocked.** Any ``*_BLOCKED`` head ends the run as blocked, from any step.
2. **Artifact gate.** A declared artifact is verified, or "nothing to do" routes
   onward. This runs before every routing decision, *including an end step's* — a
   step declaring both ``require_file`` and ``end`` used to have its gate skipped,
   which made the declaration a silent no-op.
3. **End.** A step with no routing map terminates at its declared state.
4. **Exhausted.** A route, by edge or skip, back into a step this run has already visited caps at
   that step's ``max_rounds`` and then terminates.
5. **Edge.** Otherwise, the matched signal's target. An edge or skip into a
   ``blocked`` end terminates there, as an end step does.

Two orderings are load-bearing. A blocked signal is checked *before* the routing
map, so a step cannot route itself out of a blocked state by declaring a matching
edge. And the gate runs before the end branch, so ``require_file`` means the same
thing on every step.
"""

from __future__ import annotations

from typing import Any

from glide.errors import Fail, LoopCapUnrouted
from glide.examine import is_file
from glide.jsonio import require_inside
from glide.ledger import artifact_is_empty
from glide.outcomerecord import BLOCKED
from glide.signals import END_TOKENS, is_blocked, match_signal, signal_head


def route_target(step: dict[str, Any], line: str) -> str | None:
    """Work out where a recovery signal would have routed.

    Args:
        step: The step's definition.
        line: The signal line.

    Returns:
        The target, or ``None`` for a blocked signal.

    Raises:
        Fail: The signal matches none of the step's edges, and is not a terminal
            token. Recovering with a signal the pipeline never declared would
            advance the run on an invented route.
    """
    head = signal_head(line)
    if is_blocked(head):
        return None
    if "when" in step:
        key = match_signal(line, step["when"])
        if key is None:
            raise Fail(
                f"--mark-done: signal {line!r} matches none of {sorted(step['when'])}"
            )
        return str(step["when"][key])
    if not head.endswith(END_TOKENS):
        raise Fail(
            f"--mark-done: signal {line!r} is not a DONE/APPROVED/REJECTED signal"
        )
    return str(step["end"])


def decide(
    run: Any,
    step_id: str,
    step: dict[str, Any],
    signal: str,
    event: dict[str, Any],
) -> dict[str, Any]:
    """Decide where a signalled step routes.

    Args:
        run: The run being driven.
        step_id: The step that signalled.
        step: Its definition.
        signal: The signal line.
        event: The event being built, mutated in place to record the decision.

    Returns:
        A mapping with either ``blocked``, ``terminal`` (with ``state`` and
        ``via``), or ``target`` and ``via``.

    Raises:
        Fail: The signal matches no edge, or a loop cap is hit with no
            ``on_exhausted`` to fall back to. A cap with no fallback is a
            pipeline bug, and routing onward anyway would silently ignore it.
    """
    head = signal_head(signal)
    if is_blocked(head):
        event["via"] = "blocked"
        event["routed_to"] = "blocked"
        return {"blocked": True}
    # The artifact gate runs before *any* routing decision, including an end
    # step's. A step declaring both `require_file` and `end` used to have its gate
    # skipped entirely, which made the declaration a silent no-op — the worst kind
    # of declaration, because it reads as protection and is not.
    skip_to = skip_target(run, step_id, step, event)
    if skip_to is not None:
        return _route(run, step_id, step, skip_to, "skip", event)
    if "end" in step:
        event["via"] = "end"
        event["routed_to"] = step["end"]
        return {"terminal": True, "state": str(step["end"]), "via": "end"}
    key = match_signal(signal, step["when"])
    if key is None:
        raise Fail(f"step {step_id}: missing expected signal; signal was: {signal}")
    return _route(run, step_id, step, str(step["when"][key]), "edge", event)


def loop_route(run: Any, step_id: str, step: dict[str, Any], signal: str) -> str:
    """Return where the routing loop sends a completion, the round cap included.

    Args:
        run: The run being driven.
        step_id: The step that signalled.
        step: Its definition.
        signal: The signal line, which is not a blocked signal.

    Returns:
        The next step, or the end state the run reaches.

    Raises:
        Fail: As :func:`decide` raises.
    """
    decision = decide(run, step_id, step, signal, {})
    return str(decision.get("state", decision.get("target")))


def _route(
    run: Any,
    step_id: str,
    step: dict[str, Any],
    target: str,
    via: str,
    event: dict[str, Any],
) -> dict[str, Any]:
    """Route to a target, or to ``on_exhausted`` when the target's loop cap is reached.

    Shared by the skip and edge branches, so a skip back into a capped step obeys the
    cap the same way an edge does.

    Args:
        run: The run being driven.
        step_id: The step that signalled.
        step: Its definition.
        target: Where it is routing.
        via: The route kind recorded on the event, ``skip`` or ``edge``.
        event: The event being built, mutated in place.

    Returns:
        A mapping with ``terminal``, ``state`` and ``via``, or ``target`` and ``via``.

    Raises:
        Fail: The cap is reached and the step has no ``on_exhausted``.
    """
    if loop_exhausted(run, step_id, target):
        if "on_exhausted" not in step:
            raise LoopCapUnrouted(
                f"step {step_id}: loop cap hit with no on_exhausted; to go on, run "
                f"with --mark-done {step_id} SIGNAL --force to accept its work, or "
                f"with --from-step {step_id} to run it again"
            )
        event["via"] = "exhausted"
        event["routed_to"] = step["on_exhausted"]
        return {
            "terminal": True,
            "state": str(step["on_exhausted"]),
            "via": "exhausted",
        }
    event["via"] = via
    event["routed_to"] = target
    if target == BLOCKED and target in run.pipe.ends:
        # A blocked end is resumable. Ending here, as a step's ``end`` does,
        # leaves the resume state at this step, so the next start runs it again.
        return {"terminal": True, "state": target, "via": via}
    return {"target": target, "via": via}


def skip_target(
    run: Any, step_id: str, step: dict[str, Any], event: dict[str, Any]
) -> str | None:
    """Return the skip target when this step's artifact says there is nothing to do.

    A required artifact that is *missing* is a failure, not an empty one: the step
    claimed it would produce a file and did not. An artifact that is present but
    carries nothing actionable is a legitimate "nothing to do".

    Args:
        run: The run being driven.
        step_id: The step that signalled.
        step: Its definition.
        event: The event being built, mutated in place.

    Returns:
        The skip target, or ``None``.

    Raises:
        Fail: A required artifact is missing or unreadable.
    """
    if "require_file" not in step and "skip_when_empty" not in step:
        return None
    rel = step.get("require_file")
    if rel is None:
        empty = True
    else:
        path = require_inside(run.run_dir, rel, "require_file")
        if not is_file(path, "require_file"):
            raise Fail(f"step {step_id}: signal received but {path} missing")
        empty = artifact_is_empty(path)
    if "skip_when_empty" in step and empty:
        event["via"] = "skip"
        event["routed_to"] = str(step["skip_when_empty"])
        return str(step["skip_when_empty"])
    return None


def loop_exhausted(run: Any, step_id: str, target: str) -> bool:
    """Whether routing into an already-visited step has hit the round cap.

    The cap is on the *current* step's ``max_rounds``, counted by its own visits.
    Counting the target's visits instead would let a loop that alternates between
    two steps run forever, because neither ever accumulates visits on its own.

    The visit that reruns a step named with ``--from-step`` is exempt: the operator
    asked for that step to run, and a cap reached by its earlier visits would stop
    the rerun with no way to continue. A rerun visit that was interrupted before the
    ledger recorded it, or ended on a ``*_BLOCKED`` signal, keeps the exemption on the
    resume that runs it again. Later visits count again. See PHILOSOPHY.md, belief 2
    and belief 6 (glide issues #132 and #211).

    Args:
        run: The run being driven.
        step_id: The step that signalled.
        target: Where it is routing.

    Returns:
        Whether the cap is reached.
    """
    if run.rerun_step == step_id:
        return False
    visits = run.visits.get(step_id, 0)
    return target in run.visits and visits >= run.pipe.rounds_for(step_id)


__all__ = ["decide", "loop_exhausted", "loop_route", "route_target", "skip_target"]
