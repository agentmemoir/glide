# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Which steps every path to a given step must pass through.

A run directory or ``--from-step`` can name the step to go on at. The safety property
that makes that safe is a *dominator*: a step every walk from the pipeline's start to the
target must pass through. Its inputs can only exist if that step completed, so a
resume at the target is only legitimate once the dominator has a completion record.

The fixpoint below is the textbook iterative dataflow over predecessors. It is
computed on the step graph only, so it never has to reason about which signals a
run will actually emit — a step with a ``skip_when_empty`` edge still dominates
nothing extra, because a run may legitimately bypass it.
"""

from __future__ import annotations

from typing import Any

from glide.authority import load_ledger
from glide.errors import Fail
from glide.jsonio import maybe_record


def successors(steps: dict[str, dict[str, Any]]) -> dict[str, set[str]]:
    """Return each step's successors, counting every way it can route onward.

    Args:
        steps: The pipeline's step mapping.

    Returns:
        Step id to the set of step ids it can route to directly. Terminal states
        are not included: they are not steps and have no steps after them.
    """
    out: dict[str, set[str]] = {sid: set() for sid in steps}
    for sid, step in steps.items():
        targets = list(step.get("when", {}).values())
        for key in ("skip_when_empty", "on_exhausted"):
            if step.get(key) is not None:
                targets.append(step[key])
        for target in targets:
            if target in steps:
                out[sid].add(target)
    return out


def dominators(pipe: Any) -> dict[str, set[str]]:
    """Return the steps that dominate each step.

    Args:
        pipe: The validated pipeline.

    Returns:
        Step id to the set of steps every start-to-it walk must pass through. Each
        set includes the step itself, so a step is its own dominator.
    """
    steps = pipe.steps
    succ = successors(steps)
    dom: dict[str, set[str]] = {sid: set(steps) for sid in steps}
    dom[pipe.start] = {pipe.start}
    changed = True
    while changed:
        changed = False
        for sid in steps:
            if sid == pipe.start:
                continue
            preds = [p for p in steps if sid in succ[p]]
            new = set(steps)
            for pred in preds:
                new &= dom[pred]
            new |= {sid}
            if new != dom[sid]:
                dom[sid] = new
                changed = True
    return dom


def require_predecessors(
    run: Any, target: str, source: str, finishing: str | None = None
) -> None:
    """Refuse a step while a step that every path to it passes has no record.

    Args:
        run: The run being continued.
        target: The step to start or record.
        source: What names the step, for the message.
        finishing: A step whose completion is about to be recorded, if any.

    Raises:
        Fail: A dominator of the target has no completion record. Its inputs were
            never produced, so nothing shows that the work it depends on happened.
    """
    proven = dominators(run.pipe)
    ledger = load_ledger(run.run_dir) or {"steps": {}}
    required = proven[target] - {target, finishing}
    missing = sorted(required - set(ledger["steps"]))
    if missing:
        # Dominators form a chain, so the earliest one has the fewest of its own.
        first = min(missing, key=lambda sid: len(proven[sid]))
        raise Fail(
            f"{source} {target}: unproven predecessors {missing} (no completion "
            f"record); go on with --from-step {first}, or start over with --fresh"
        )


def predecessor(
    steps: dict[str, dict[str, Any]],
    events: list[dict[str, Any]],
    completed: dict[str, Any],
    target: str,
) -> str | None:
    """Return the step whose completion last routed to a step.

    An automatic repair or ``--mark-done`` once wrote its event with no
    ``routed_to``. The route of such an event is read from the ledger entry of the
    same visit. A later visit replaces that entry, so an earlier visit takes the next
    event's step, when the pipeline has an edge to it.

    Args:
        steps: The pipeline's step mapping.
        events: The run's events, oldest first.
        completed: The ledger's step entries.
        target: The step that was routed to.

    Returns:
        The step id, or ``None`` when no event is known to route there.
    """
    edges = successors(steps)
    following = ""
    for event in reversed(events):
        sid = event.get("step")
        if not isinstance(sid, str):
            continue
        routed = event.get("routed_to")
        if routed is None:
            entry = maybe_record(completed.get(sid)) or {}
            if entry.get("visits") == event.get("visits"):
                routed = entry.get("routed_to")
            elif following in edges.get(sid, ()):
                routed = following
        if routed == target:
            return sid
        following = sid
    return None


__all__ = ["dominators", "predecessor", "require_predecessors", "successors"]
