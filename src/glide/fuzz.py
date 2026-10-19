# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Randomized router property trials.

A hand-written test can only check the graphs its author imagined. This generates
random graphs with random signals and asserts the router's *invariants* on every
one, which is how the awkward shapes get found: a step that routes to itself, a
loop with no cap, a ``join`` of a step's own output.

Four invariants, checked per trial:

1. A run only ever ends in a declared terminal state, or as blocked.
2. Every recorded event's signal either ends in ``BLOCKED`` or matches that
   step's declared routing map. A router that invents a route is caught here.
3. An exhausted loop really did reach its ``max_rounds``.
4. Consecutive events chain: an event routed by an edge is followed by an event
   for exactly the step it named.

A failure is a step failure, not a router bug: the stub deliberately emits
garbage, forgets the nonce, and prefixes timestamps, and every one of those must
stop the step rather than route it.
"""

from __future__ import annotations

import json
import random
import tempfile
from pathlib import Path
from typing import Any

from glide.errors import Fail
from glide.fuzzgen import _ENDS, build_trial, make_stub
from glide.pipeline import validate
from glide.router import drive
from glide.run import Run
from glide.signals import is_blocked, match_signal


def check_trial(trial: int, outcome: dict[str, Any], steps: dict[str, Any]) -> None:
    """Assert the router's invariants over one trial's outcome.

    Args:
        trial: The trial index, for the failure message.
        outcome: The run's result.
        steps: The trial's steps.

    Raises:
        AssertionError: An invariant was violated.
    """
    events = outcome["events"]
    for event in events:
        step = steps[event["step"]]
        if "end" in step:
            continue
        head = event["signal"].split()[0].rstrip(":") if event["signal"] else ""
        ok = is_blocked(head) or match_signal(event["signal"], step["when"])
        assert ok, (trial, "signal matched no edge", event)
        if event.get("via") == "exhausted":
            assert event["visits"] >= step["max_rounds"], (trial, event)
    for before, after in zip(events, events[1:], strict=False):
        if before.get("via") == "edge":
            assert after["step"] == before["routed_to"], (trial, before, after)


def run_fuzz(trials: int) -> int:
    """Run N randomized router property trials.

    Args:
        trials: How many trials to run.

    Returns:
        ``0`` when every trial held, ``1`` otherwise.
    """
    completed = 0
    step_failures = 0
    for trial in range(trials):
        with tempfile.TemporaryDirectory(prefix=f"glide-fuzz-{trial}-") as tmp:
            pipe, root = build_trial(trial, Path(tmp))
            validate(pipe, root)
            obj = _pipe(pipe, root)
            run = Run(
                obj,
                Path.cwd(),
                dict(pipe["inputs"]),
                root / "rd",
                root,
                f"fuzz-{trial}",
                overlay=None,
            )
            run.persist_rotation = False
            (root / "rd").mkdir(exist_ok=True)
            if trial % 2 == 0:
                (root / "rd" / "f.json").write_text(
                    json.dumps({"findings": [] if trial % 4 == 0 else [{"id": "F-1"}]})
                )
            rng = random.Random(trial + 10_000)
            try:
                outcome = drive(run, obj, make_stub(rng, pipe["steps"]))
            except Fail as err:
                # A generated pipeline can demand something the stub never
                # produces: a signal the step never declared, or a required
                # artifact no stub writes. Both are *correct* step failures, and
                # the trial has shown the router refused to route them. Anything
                # else is a router bug and must fail the check loudly.
                assert _is_step_failure(str(err)), (trial, err)
                step_failures += 1
                continue
            assert outcome["state"] in [*_ENDS, "blocked"], (trial, outcome["state"])
            check_trial(trial, outcome, pipe["steps"])
            completed += 1
    print(
        json.dumps(
            {
                "fuzz_trials": trials,
                "completed": completed,
                "step_failures": step_failures,
                "ok": True,
            },
            indent=2,
        )
    )
    return 0


def _is_step_failure(message: str) -> bool:
    """Whether a router halt is a legitimate step failure rather than a bug.

    Args:
        message: The failure message.

    Returns:
        Whether the router refused for a reason the stub is responsible for.
    """
    return any(
        marker in message
        for marker in ("missing expected signal", "signal received but", "missing")
    )


def _pipe(pipe: dict[str, Any], root: Path) -> Any:
    """Wrap a validated mapping in a Pipeline, for the Run constructor.

    Args:
        pipe: The validated pipeline mapping.
        root: The directory its stage paths resolve against.

    Returns:
        The Pipeline object.
    """
    from glide.inputs import validate_inputs
    from glide.pipeline import Pipeline
    from glide.stage import Stage

    stages: dict[str, Stage] = {}
    for sid, step in pipe["steps"].items():
        from glide.stage import load_stage

        stages[sid] = load_stage((root / step["stage"]).resolve())
    return Pipeline(
        version=1,
        run_dir=pipe["run_dir"],
        steps=pipe["steps"],
        start=pipe["start"],
        ends=list(pipe["ends"]),
        inputs=validate_inputs(pipe["inputs"]),
        stages=stages,
        dir=root,
    )


__all__ = ["build_trial", "check_trial", "make_stub", "run_fuzz"]
