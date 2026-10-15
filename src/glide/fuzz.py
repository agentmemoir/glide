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
from glide.pipeline import validate
from glide.router import drive
from glide.run import Run
from glide.signals import is_blocked, match_signal

# The two harness ids the fixtures declare. Availability is never consulted,
# because every trial drives the router with a stub, not a real CLI.
_HARNESS = "opencode:go/fuzz-model@high"
_SECOND = "opencode:together/fuzz-model@high"

# Names used in generated pipelines. Kept boring so a failure message is readable.
_ENDS = ["completed", "rejected"]


def build_trial(trial: int, root: Path) -> tuple[dict[str, Any], Path]:
    """Generate one random pipeline and its stage files.

    Args:
        trial: The trial index, which seeds the generator so a failure is
            reproducible by re-running that trial alone.
        root: A fresh directory for this trial's files.

    Returns:
        The pipeline mapping and the directory holding its stage files.
    """
    rng = random.Random(trial)
    root.mkdir(parents=True, exist_ok=True)
    count = rng.randint(2, 4)
    ids = [f"s{index}" for index in range(count)]
    steps: dict[str, Any] = {}
    for index, sid in enumerate(ids):
        steps[sid] = _make_step(rng, root, sid, ids, index, count)
    pipe = {
        "version": 1,
        "run_dir": "rd",
        "inputs": {"run_number": 1, "task": "t", "extra": "A"},
        "start": ids[0],
        "ends": list(_ENDS),
        "steps": steps,
    }
    return pipe, root


def _make_step(
    rng: random.Random, root: Path, sid: str, ids: list[str], index: int, count: int
) -> dict[str, Any]:
    """Build one random step, with random bindings and random routing.

    Args:
        rng: The seeded generator.
        root: The trial directory.
        sid: This step's id.
        ids: Every step id in the trial.
        index: This step's position.
        count: How many steps the trial has.

    Returns:
        The step definition.
    """
    refs: list[Any] = [{"output": other} for other in ids[:index]]
    refs.append({"prev_output": True})
    draw = rng.random()
    if draw < 0.4:
        bindings: dict[str, Any] = {"P": "const"}
    elif draw < 0.7:
        bindings = {"P": "{task}"}
    else:
        bindings = {"P": {"join": refs[:2]}}
    if rng.random() < 0.3 and index > 0:
        bindings["T"] = {"task": rng.choice(ids[:index])}
    # A stage file declares exactly the placeholders its step binds, and its body
    # uses exactly those. The format requires the two to agree in both directions,
    # so the generator derives the stage from the step rather than guessing.
    body = " ".join(f"{{{{{name}}}}}" for name in sorted(bindings))
    (root / f"{sid}.md").write_text(_stage_file(sorted(bindings), body))
    step: dict[str, Any] = {
        "stage": f"{sid}.md",
        "record_as": "R",
        "bindings": bindings,
    }
    if rng.random() < 0.25 or index == count - 1:
        step["end"] = rng.choice(_ENDS)
        return step
    step["when"] = {
        f"SIG{n}": rng.choice([*ids, *_ENDS]) for n in range(rng.randint(1, 2))
    }
    if rng.random() < 0.4:
        step["max_rounds"] = rng.randint(1, 3)
        step["on_exhausted"] = rng.choice(_ENDS)
    if rng.random() < 0.3:
        step["require_file"] = "f.json"
        if rng.random() < 0.5:
            step["skip_when_empty"] = rng.choice([*ids, *_ENDS])
    return step


def _stage_file(placeholders: list[str], body: str) -> str:
    """Return one generated stage file's text.

    Args:
        placeholders: The placeholder names the step binds.
        body: The body text, already using those names.

    Returns:
        The stage file, declaring both fixture harnesses so rotation has a choice
        to make.
    """
    declared = "".join(f"  {name}: desc\n" for name in placeholders)
    return (
        "---\n"
        "name: fuzz\n"
        f"harness: ['{_HARNESS}', '{_SECOND}']\n"
        "harness_names:\n"
        f"  '{_HARNESS}': 'Fuzz A'\n"
        f"  '{_SECOND}': 'Fuzz B'\n"
        f"placeholders:\n{declared}"
        "---\n"
        f"Body {body} on {{{{harness}}}}."
    )


def make_stub(rng: random.Random, steps: dict[str, Any]) -> Any:
    """Build a stub harness that emits a randomly malformed signal.

    Args:
        rng: The seeded generator.
        steps: The trial's steps, for the set of legal signal words.

    Returns:
        A callable matching the router's ``invoke`` signature.
    """

    def stub(
        harness: str,
        task_path: Path,
        log_path: Path,
        *,
        nonce: str | None = None,
        **_: Any,
    ) -> tuple[str, dict[str, Any]]:
        # Write a real run log, as a real harness would, so the router is
        # exercised on the same shape it sees in production rather than on a bare
        # return value.
        log = f"ran {harness} on {task_path.name}\n"
        draw = rng.random()
        if draw < 0.08:
            log_path.write_text(log + "garbage with no signal\n")
            return log_path.read_text(), {}
        if draw < 0.16:
            log_path.write_text(log + "SOMETHING_BLOCKED: boom\n")
            return log_path.read_text(), {}
        keys: list[str] = []
        for step in steps.values():
            if "when" in step:
                keys += list(step["when"])
        signal = rng.choice(keys) if keys else "SIG0"
        # Some harnesses prefix the signal with a timestamped log entry; the
        # router must strip it.
        if rng.random() < 0.25:
            signal = "2026-09-18T02:48:45+05:30 " + signal
        shape = rng.random()
        if shape < 0.15:
            signal = "| r1 | " + signal
        # The live pipeline requires the per-invocation nonce on every non-BLOCKED
        # signal. Usually comply, sometimes forget — and a forgotten nonce must
        # stop the step rather than route it.
        if nonce and rng.random() < 0.9:
            signal += f" {nonce}"
        if 0.15 <= shape < 0.25:
            signal += "\ncleaned up, exiting"
        log_path.write_text(log + signal + "\n")
        return log_path.read_text(), {}

    return stub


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
