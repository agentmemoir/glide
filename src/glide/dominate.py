# Copyright 2026 Agent Memoir Developers (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Which steps every path to a given step must pass through.

``--from-step`` lets an operator jump to a step. The safety property that makes
that safe is a *dominator*: a step every walk from the pipeline's start to the
target must pass through. Its inputs can only exist if that step completed, so a
resume at the target is only legitimate once the dominator has a completion record.

The fixpoint below is the textbook iterative dataflow over predecessors. It is
computed on the step graph only, so it never has to reason about which signals a
run will actually emit — a step with a ``skip_when_empty`` edge still dominates
nothing extra, because a run may legitimately bypass it.
"""

from __future__ import annotations

from typing import Any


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


__all__ = ["dominators", "successors"]
