# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""An overlay feeds the existing planner, rotation, and completion records."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from builders import HARNESS_A, HARNESS_B, HARNESS_C, NAMES, ledger_of, stub_invoke
from glide.cliparse import EXIT_OK
from glide.errors import Fail
from glide.harness.overlay import Overlay
from glide.pipeline import load
from glide.plan import plan_harnesses, save_plan
from glide.router import drive
from glide.run import Run
from glide.runner_app import execute
from glide.runprep import load_resume
from planfix import always
from steps import edge_step, one_step
from test_authority import build_run

LOCAL = "opencode:local/model@high"


def test_overlay_replaces_only_named_steps(build: Any, tmp_path: Path) -> None:
    """A partial overlay leaves the other stage's defaults intact."""
    run = build_run(build, {"s": one_step(), "t": one_step()}, tmp_path)
    run.overlay = Overlay(stages={"s": [HARNESS_B, HARNESS_C]})
    run.plan = None
    assert run.harnesses("s") == [HARNESS_B, HARNESS_C]
    assert run.harnesses("t") == [HARNESS_A]
    assert run.preview_harness("s") == HARNESS_B

    def lookup(name: str) -> str:
        return f"/stub/{name}"

    plan, _ = plan_harnesses(run, lookup=lookup)
    assert plan["steps"]["s"]["harness"] == HARNESS_B
    assert plan["steps"]["t"]["harness"] == HARNESS_A


@pytest.mark.parametrize(
    ("offset", "binary", "chosen", "next_count", "skipped"),
    [
        (0, "opencode", LOCAL, 1, []),
        (1, "agy", HARNESS_B, 2, []),
        (0, "agy", HARNESS_B, 2, [{"harness": LOCAL, "missing_binary": "opencode"}]),
    ],
)
def test_overlay_rotation_and_skips(
    build: Any,
    tmp_path: Path,
    offset: int,
    binary: str,
    chosen: str,
    next_count: int,
    skipped: list[dict[str, str]],
) -> None:
    """The effective list follows the same counter and missing-CLI walk."""
    run = build_run(build, {"s": one_step()}, tmp_path)
    run.overlay = Overlay(stages={"s": [LOCAL, HARNESS_B]})
    plan, _ = plan_harnesses(run, offsets={"s": offset}, lookup=always(binary))
    entry = plan["steps"]["s"]
    assert (entry["harness"], entry["next_count"], entry["skipped"]) == (
        chosen,
        next_count,
        skipped,
    )


def test_overlay_all_missing_stops_without_plan_files(
    build: Any, tmp_path: Path
) -> None:
    """Planning cannot fall back to an installed committed-stage harness."""
    run = build_run(build, {"s": one_step()}, tmp_path)
    run.overlay = Overlay(stages={"s": [HARNESS_B]})
    with pytest.raises(Fail, match="no harness is available"):
        plan_harnesses(run, lookup=always("opencode"))
    assert not (run.run_dir / "harnesses.json").exists()


def test_resume_keeps_saved_overlay_options_and_names(
    build: Any, tmp_path: Path
) -> None:
    """A new local list cannot change the map while it still declares the choice."""
    run = build_run(build, {"s": one_step()}, tmp_path)
    run.overlay = Overlay(stages={"s": [LOCAL]}, names={LOCAL: "Local Model"})
    plan, _ = plan_harnesses(run, lookup=always("opencode"))
    save_plan(run.run_dir, plan)
    saved = (run.run_dir / "harnesses.json").read_bytes()
    run.overlay = Overlay(stages={"s": [HARNESS_C, LOCAL]}, names={LOCAL: "Renamed"})
    resumed, changed = plan_harnesses(run, lookup=always("opencode"))
    # The derivation marks a kept choice as "saved" provenance, so the resumed
    # entry differs from the decided one by that field alone.
    assert resumed["steps"]["s"] == {**plan["steps"]["s"], "selected_by": "saved"}
    assert changed is True
    assert (run.run_dir / "harnesses.json").read_bytes() == saved
    run.plan = resumed
    assert run.display_name("s", LOCAL) == "Local Model"
    assert run.display_any(LOCAL) == "Local Model"
    run.overlay = None
    with pytest.raises(Fail, match="is not declared for this step"):
        plan_harnesses(run, lookup=always("opencode"))
    run.overlay = Overlay(stages={"s": [HARNESS_C]})
    fresh, changed = plan_harnesses(run, fresh=True, lookup=always("cmd"))
    assert fresh["steps"]["s"]["harness"] == HARNESS_C
    assert changed is True


def test_resume_rejects_unreadable_saved_plan(build: Any, tmp_path: Path) -> None:
    """A damaged record cannot silently become a different model choice."""
    run = build_run(build, {"s": one_step()}, tmp_path)
    run.overlay = Overlay(stages={"s": [LOCAL]})
    (run.run_dir / "harnesses.json").write_text("{broken")
    with pytest.raises(Fail, match="harnesses.json"):
        plan_harnesses(run, lookup=always("opencode"))


def test_live_holds_the_last_good_harness_on_a_damaged_effort(
    build: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A damaged saved effort warns once, holds the last good harness, and runs."""
    run = build_run(build, {"s": one_step(), "t": one_step()}, tmp_path)
    run.overlay = Overlay(stages={"s": [LOCAL], "t": [HARNESS_B]})

    def lookup(name: str) -> str:
        return f"/stub/{name}"

    plan, _ = plan_harnesses(run, lookup=lookup)
    save_plan(run.run_dir, plan)
    damaged = "opencode:bad/model@NOT_AN_EFFORT"
    plan_file = run.run_dir / "harnesses.json"
    saved = json.loads(plan_file.read_text())
    saved["steps"]["t"]["harness"] = damaged
    saved["steps"]["t"]["options"][0]["harness"] = damaged
    plan_file.write_text(json.dumps(saved))
    hooks: list[str] = []

    def record_hook(point: str, **kwargs: Any) -> None:
        hooks.append(point)

    monkeypatch.setattr(run, "hook", record_hook)

    def stub_lookup(name: str) -> str:
        """Report every stub binary as installed."""
        return f"/stub/{name}"

    monkeypatch.setattr("glide.runner_app._lookup", lambda: stub_lookup)
    monkeypatch.setattr("glide.invoke.invoke", stub_invoke({"s": "S_DONE"}))

    result = execute(run, SimpleNamespace(fresh=False, customize_harness=False))

    assert result == EXIT_OK
    assert "pre_run" in hooks
    err = capsys.readouterr().err
    assert "not a known harness id" in err and damaged in err
    assert str(plan_file) in err


@pytest.mark.parametrize("damage", ["step", "null", "options", "counter"])
def test_resume_rejects_malformed_saved_overlay_entry(
    build: Any,
    tmp_path: Path,
    damage: str,
) -> None:
    """Corrupt saved choices must stop rather than pick a new model.

    A harness-only edit is not corruption: it is honored, see
    ``test_resume_honors_a_harness_only_edit`` below.
    """
    run = build_run(build, {"s": one_step()}, tmp_path)
    run.overlay = Overlay(stages={"s": [LOCAL]})
    plan, _ = plan_harnesses(run, lookup=always("opencode"))
    if damage in {"step", "null"}:
        plan["steps"]["s"] = "broken" if damage == "step" else None
    elif damage == "options":
        plan["steps"]["s"]["options"] = []
    else:
        plan["steps"]["s"]["index"] = True
    save_plan(run.run_dir, plan)
    with pytest.raises(Fail, match=r"plan: .*saved s"):
        plan_harnesses(run, lookup=always("opencode"))


def test_resume_honors_a_harness_only_edit(build: Any, tmp_path: Path) -> None:
    """An edited harness wins even with a stale index and no display edit."""
    run = build_run(build, {"s": one_step()}, tmp_path)
    run.overlay = Overlay(stages={"s": [LOCAL, HARNESS_B]})
    plan, _ = plan_harnesses(run, lookup=always("opencode"))
    plan["steps"]["s"]["harness"] = HARNESS_B
    save_plan(run.run_dir, plan)
    resumed, _changed = plan_harnesses(run, lookup=lambda name: f"/stub/{name}")
    assert resumed["steps"]["s"]["harness"] == HARNESS_B


@pytest.mark.parametrize("mapped", [True, False])
def test_overlay_names_reach_plan_and_ledger(
    build: Any,
    tmp_path: Path,
    mapped: bool,
) -> None:
    """New ids keep their name through the actual completion path."""
    run = build_run(build, {"s": one_step()}, tmp_path)
    run.overlay = Overlay(
        stages={"s": [LOCAL]}, names={LOCAL: "Local Model"} if mapped else {}
    )
    run.plan, _ = plan_harnesses(run, lookup=always("opencode"))
    run.persist_rotation = False
    expected = "Local Model" if mapped else LOCAL
    assert run.display_any(LOCAL) == expected
    assert run.plan["steps"]["s"]["display"] == expected
    outcome = drive(run, run.pipe, stub_invoke())
    assert outcome["state"] == "completed"
    record = ledger_of(run.run_dir)["steps"]["s"]
    assert record["harness"] == LOCAL
    assert record["agent"] == expected


def test_stage_names_win_over_overlay_names(build: Any, tmp_path: Path) -> None:
    """The settled name rule keeps a stage's own display label."""
    run = build_run(build, {"s": one_step()}, tmp_path)
    run.overlay = Overlay(stages={"s": [HARNESS_A]}, names={HARNESS_A: "Local Label"})
    assert run.display_name("s", HARNESS_A) == NAMES[HARNESS_A]
    assert run.display_any(HARNESS_A) == NAMES[HARNESS_A]


def test_no_overlay_plan_bytes_stay_unchanged(
    build: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Keep origin/main's two-step no-overlay selection and saved JSON shape."""
    monkeypatch.setattr("glide.plan._now", lambda: "fixed-time")
    run = build_run(build, {"s": one_step(), "t": one_step()}, tmp_path)
    plan, _ = plan_harnesses(run, lookup=always("opencode"))
    expected_step = {
        "index": 0,
        "harness": HARNESS_A,
        "display": "Alpha One",
        "offset": 0,
        "next_count": 1,
        "skipped": [],
        "options": [
            {
                "harness": HARNESS_A,
                "display": "Alpha One",
                "binary": "opencode",
                "available": True,
            }
        ],
        "selected_by": "runner",
    }
    expected = {
        "version": 1,
        "run_id": "rd",
        "pipeline": str(run.pipe_path),
        "rotation_key": "rk",
        "created_at": "fixed-time",
        "source": "auto",
        "steps": {"s": expected_step, "t": expected_step},
    }
    assert plan == expected
    save_plan(run.run_dir, plan)
    plan_path = run.run_dir / "harnesses.json"
    expected_wire = json.dumps(expected, indent=2)
    assert plan_path.read_text() == expected_wire
    resumed, changed = plan_harnesses(run, lookup=always("opencode"))
    # A resume re-derives each entry from its saved harness, which marks the
    # choice "saved"; the file's bytes stay untouched either way.
    resumed_entry = {**expected_step, "selected_by": "saved"}
    assert resumed == {**expected, "steps": {"s": resumed_entry, "t": resumed_entry}}
    assert changed is True
    assert plan_path.read_text() == expected_wire


def _stub_lookup(name: str) -> str:
    """Resolve every harness to a stub path, as the other plan tests do."""
    return f"/stub/{name}"


def test_resume_with_the_overlay_removed_still_proves_its_completed_step(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The saved names prove a step the overlay ran, even with the overlay gone.

    Source: runprep.load_resume verifies the ledger before the saved harness map is
    loaded, so `display_any` used the current overlay names and rejected the entry.
    """
    # The engine's PATH lookup is replaced, so the test needs no executable on PATH.
    monkeypatch.setattr("glide.runharness.harness_lookup", _stub_lookup)
    steps = {"a": edge_step(A_DONE="b"), "b": one_step()}
    run = build_run(build, steps, tmp_path)
    run.overlay = Overlay(stages={"a": [LOCAL]}, names={LOCAL: "Local Model"})
    run.plan, _ = plan_harnesses(run, lookup=always("opencode"))
    save_plan(run.run_dir, run.plan)
    run.persist_rotation = False
    outcome = drive(run, run.pipe, stub_invoke({"a": "A_DONE", "b": "B_BLOCKED"}))
    assert outcome["state"] == "blocked"
    assert ledger_of(run.run_dir)["steps"]["a"]["agent"] == "Local Model"

    # A resumed run has no decided map yet: the saved one is read by the resume check.
    resumed = Run(
        load(build(steps)), tmp_path, {"run_number": 1}, run.run_dir, tmp_path, "rk"
    )
    assert resumed.overlay is None
    snapshot = load_resume(
        resumed, SimpleNamespace(resume=True, from_step=None, fresh=False)
    )
    assert snapshot is not None
    assert snapshot["current"] == "b"
