# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The random material one fuzz trial is built from.

Split out of :mod:`glide.fuzz` so that file stays inside the size ceiling.
Everything here is a draw: the pipeline, the stage files it declares, and the
stub harness that emits a randomly malformed signal. Nothing here runs the
router or judges what came back.

Every draw comes from a generator seeded by the trial index, so a failure is
reproducible by re-running that one trial alone.

## Does not own

Driving the router and asserting its invariants — :mod:`glide.fuzz`. The
pipeline and stage formats themselves — :mod:`glide.pipeline` and
:mod:`glide.stage`.
"""

from __future__ import annotations

import random
from pathlib import Path
from typing import Any

from glide.harness.registry import binary_for

# The two harness ids the fixtures declare. Every trial drives the router with a
# stub, so no real CLI is ever launched; the lookup below only decides whether
# a trial may start.
_HARNESS = "opencode:go/fuzz-model@high"
_SECOND = "opencode:together/fuzz-model@high"
HARNESSES = (_HARNESS, _SECOND)

# The executables the fixture's own harnesses need. The fuzz run never launches
# them, so the paths are fiction: they only answer the availability check.
_FIXTURE_BINARIES = frozenset(binary_for(harness) for harness in HARNESSES)

# Names used in generated pipelines. Kept boring so a failure message is readable.
_ENDS = ["completed", "rejected"]


def fixture_lookup(name: str) -> str | None:
    """Report the fixture's own harness CLIs as installed.

    A trial drives the router with a stub, so no real CLI is launched and
    availability never changes what a trial runs. It only decides whether the
    trial may start, and the fixture's own harnesses must start on every host.

    Args:
        name: The executable name the engine asks about.

    Returns:
        A path for the fixture's own CLI, or ``None`` for every other CLI.
    """
    if name in _FIXTURE_BINARIES:
        return f"/fuzz-fixture/{name}"
    return None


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
    # A routing step always declares its cap: a revisit without one is a config
    # error under the default cap, so a random cycle must never be generated bare.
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


__all__ = ["HARNESSES", "build_trial", "fixture_lookup", "make_stub"]
