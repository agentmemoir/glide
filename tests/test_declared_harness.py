# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A saved harness map picks from the declared harnesses and never adds one.

Source: ``glide/planentry.py`` and ``glide/plan.py``. The stage file and the
harness overlay say which harnesses may run a step. ``harnesses.json`` lies in
the run directory, so an entry in it is a choice among those, not a declaration.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from builders import HARNESS_A, HARNESS_B, NAMES, stub_invoke
from conftest import run_args, run_for, stub_engine
from glide.cli import build_parser, build_run
from glide.cliparse import EXIT_CONFIG, EXIT_OK
from glide.errors import Fail
from glide.harness.overlay import Overlay
from glide.plan import plan_harnesses, save_plan
from glide.run import Run
from glide.runner_app import execute
from glide.selftest import run_selftest
from steps import edge_step, one_step

STEPS = {"a": edge_step(A_DONE="b"), "b": one_step()}


def found(name: str) -> str:
    """Report every binary as installed."""
    return f"/stub/{name}"


def option(harness: str) -> dict[str, Any]:
    """Return a complete saved option for a harness id."""
    binary = harness.split(":", 1)[0]
    return {"harness": harness, "display": "X", "binary": binary, "available": True}


def swap_harness(plan: dict[str, Any]) -> None:
    """Change only the harness id of the second step."""
    plan["steps"]["b"]["harness"] = HARNESS_B


def swap_with_options(plan: dict[str, Any]) -> None:
    """Change the id, and list it in the entry's own options as well."""
    plan["steps"]["b"].update(harness=HARNESS_B, options=[option(HARNESS_B)])
    plan["harness_overlay"] = True


def leave_only_options(plan: dict[str, Any]) -> None:
    """Drop the id, so the step is decided from the entry's own options."""
    plan["steps"]["b"] = {"options": [option(HARNESS_B)]}
    plan["harness_overlay"] = True


def run_with_edit(
    run: Run, monkeypatch: pytest.MonkeyPatch, change: Callable[[dict[str, Any]], None]
) -> tuple[int, list[str]]:
    """Run the pipeline and change the saved map while the first step runs."""
    stub_engine(monkeypatch)
    seen: list[str] = []
    base = stub_invoke({"a": "A_DONE"})
    plan_file = run.run_dir / "harnesses.json"

    def invoke(harness: str, *args: Any, **kwargs: Any) -> tuple[str, dict[str, Any]]:
        seen.append(harness)
        if len(seen) == 1:
            plan = json.loads(plan_file.read_text())
            change(plan)
            plan_file.write_text(json.dumps(plan))
        return base(harness, *args, **kwargs)

    monkeypatch.setattr("glide.invoke.invoke", invoke)
    return execute(run, run_args()), seen


@pytest.mark.parametrize("change", [swap_harness, swap_with_options])
@pytest.mark.parametrize("overlay", [False, True], ids=["plain", "overlay"])
def test_an_undeclared_harness_stops_before_the_step_runs(
    build: Any,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    change: Callable[[dict[str, Any]], None],
    overlay: bool,
) -> None:
    """The run stops at the step boundary, and one line says how to declare it."""
    run = run_for(build(STEPS))
    if overlay:
        run.overlay = Overlay(stages={"b": [HARNESS_A]})
    code, seen = run_with_edit(run, monkeypatch, change)
    assert (code, seen) == (EXIT_CONFIG, [HARNESS_A])
    message = json.loads(capsys.readouterr().out)["error"]
    assert f"harness '{HARNESS_B}' is not declared for this step" in message
    assert "harness list in the step's stage file" in message
    assert "stages.b in the harness overlay" in message
    assert "\n" not in message


def test_the_options_in_the_map_declare_nothing(
    build: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A step decided again from the map uses the run's list, not the entry's."""
    run = run_for(build(STEPS))
    run.overlay = Overlay(stages={"b": [HARNESS_A]})
    code, seen = run_with_edit(run, monkeypatch, leave_only_options)
    assert (code, seen) == (EXIT_OK, [HARNESS_A, HARNESS_A])


def test_a_harness_the_overlay_declares_runs(
    build: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The way the message names works: an overlay entry declares the id."""
    run = run_for(build(STEPS))
    run.overlay = Overlay(stages={"b": [HARNESS_A, HARNESS_B]})
    code, seen = run_with_edit(run, monkeypatch, swap_harness)
    assert (code, seen) == (EXIT_OK, [HARNESS_A, HARNESS_B])


def test_a_stage_harness_the_overlay_left_out_is_still_declared(
    build: Any, tmp_path: Path
) -> None:
    """Either list declares an id, and the stage's own name for it is used."""
    run = run_for(build({"s": one_step()}))
    run.overlay = Overlay(stages={"s": [HARNESS_B]}, names={HARNESS_B: "Local"})
    plan, _changed = plan_harnesses(run, lookup=found)
    plan["steps"]["s"]["harness"] = HARNESS_A
    save_plan(run.run_dir, plan)
    entry = plan_harnesses(run, lookup=found)[0]["steps"]["s"]
    assert (entry["harness"], entry["display"]) == (HARNESS_A, NAMES[HARNESS_A])


def test_an_undeclared_last_good_harness_is_not_held(build: Any) -> None:
    """The snapshot beside the map is a saved choice too, not a declaration."""
    run = run_for(build({"s": one_step()}))
    plan, _changed = plan_harnesses(run, lookup=found)
    plan["steps"]["s"]["harness"] = HARNESS_B
    save_plan(run.run_dir, plan)
    plan["steps"]["s"]["harness"] = "nosuchcli:ghost/model"
    (run.run_dir / "harnesses.json").write_text(json.dumps(plan))
    with pytest.raises(Fail, match="is not declared for this step"):
        plan_harnesses(run, lookup=found)


def test_selftest_stops_on_a_saved_harness_no_longer_declared(
    build: Any, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A bound selftest reports the stop that a resume would meet."""
    pipe = build({"s": one_step()}, inputs={"run_number": 1})
    overlay = pipe.with_name(".pipeline.json")
    overlay.write_text(json.dumps({"stages": {"s": [HARNESS_B]}}))
    args = build_parser().parse_args(
        ["selftest", "--pipeline", str(pipe), "--repo", str(tmp_path)]
    )
    first = build_run(args)
    assert first is not None
    save_plan(first.run_dir, plan_harnesses(first, lookup=found)[0])
    overlay.unlink()
    bound = build_run(args)
    assert bound is not None
    assert run_selftest(bound) == EXIT_CONFIG
    assert "is not declared for this step" in capsys.readouterr().out
