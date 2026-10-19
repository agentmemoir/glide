# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Rotation across real runs, end to end.

The unit tests prove the counter is stored and validated correctly. This one
proves the *behaviour* that matters: two consecutive runs of the same pipeline
alternate, and the count that gets persisted accounts for the availability
skips so a later run does not retry a head already known to be missing.

Split from ``test_plan.py`` because this drives the router, not the planner.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from builders import HARNESS_A, HARNESS_B, stub_invoke, write_stage
from conftest import ledger_of, resume_of
from glide.cliparse import EXIT_OK
from glide.pipeline import load
from glide.plan import plan_harnesses
from glide.rotation import load_rotation, save_rotation
from glide.router import drive
from glide.run import Run
from glide.runner_app import recover
from steps import one_step


def always(name: str | None) -> Callable[[str], str | None]:
    """Return a PATH lookup that finds exactly one executable.

    Args:
        name: The executable to report as found.

    Returns:
        The lookup callable.
    """

    def lookup(candidate: str) -> str | None:
        """Report ``candidate`` found only when it is the pinned name."""
        return f"/stub/{candidate}" if candidate == name else None

    return lookup


class TestRotationAcrossRuns:
    """End to end: consecutive runs alternate, and a resume does not rewind."""

    def test_consecutive_drives_alternate(self, build: Any, only_agy: Path) -> None:
        """The whole point of a durable counter: slot 0, then slot 1.

        Only ``agy`` is installed, so the head is skipped and slot 1 runs. The
        accepted run persists offset 0 + one skip + 1, so the next run starts at
        slot 0 from the other side and again lands on slot 1 — the *count* is what
        advances, which is what makes rotation span executions.
        """

        path = build({"s": one_step()})
        write_stage(
            path.parent / "stages",
            "s.md",
            harnesses=[HARNESS_A, HARNESS_B],
            placeholders=["X"],
        )
        picks = [_drive_once(path, "rk-a", f"rd{index}") for index in (1, 2)]
        assert picks == [HARNESS_B, HARNESS_B]

    def test_the_durable_count_advances_by_the_skips(
        self, build: Any, only_agy: Path
    ) -> None:
        """After one run the counter is 2, so a later run does not retry the head.

        Source: planentry.py, "so a later run does not retry a head already known
        to be missing."
        """

        path = build({"s": one_step()})
        write_stage(
            path.parent / "stages",
            "s.md",
            harnesses=[HARNESS_A, HARNESS_B],
            placeholders=["X"],
        )
        root = path.parent
        _drive_once(path, "rk-count", "rd1")
        assert load_rotation(root, "rk-count") == {"s": 2}

    def test_a_different_pipeline_key_is_independent(
        self, build: Any, only_agy: Path
    ) -> None:
        """Two workflows must not share a counter, or one starves the other."""

        path = build({"s": one_step()})
        write_stage(
            path.parent / "stages",
            "s.md",
            harnesses=[HARNESS_A, HARNESS_B],
            placeholders=["X"],
        )
        assert _drive_once(path, "rk-a", "rd1") == HARNESS_B
        assert _drive_once(path, "rk-b", "rd1") == HARNESS_B


class TestMarkDoneRotation:
    """``--mark-done`` must not rewind the durable counters."""

    def test_the_mark_done_flag_keeps_the_larger_durable_count(
        self, build: Any
    ) -> None:
        """A stale resume snapshot must not lower a counter a later run advanced.

        Source: issue #43. ``--mark-done`` restored ``harness_use`` straight
        from the resume snapshot, so it replaced a higher durable count with a
        lower snapshot one and a later run re-picked a model an earlier run
        already used. It now takes the max-merge path every other entry point
        uses. Driven through the flag's own entry point.
        """
        path = build({"s": one_step()})
        write_stage(
            path.parent / "stages",
            "s.md",
            harnesses=[HARNESS_A, HARNESS_B],
            placeholders=["X"],
        )
        root = path.parent
        pipe = load(path)
        run_dir = root / "rd"
        run_dir.mkdir(exist_ok=True)
        run = Run(pipe, root, {"run_number": 1}, run_dir, root, "rk")
        plan, _changed = plan_harnesses(run, lookup=always("agy"))
        run.plan = plan
        assert drive(run, pipe, stub_invoke({"s": "S_DONE"}))["state"] == "completed"

        # The durable file is ahead of the snapshot, as after an earlier run.
        save_rotation(root, "rk", {"s": 9})
        snapshot = resume_of(run_dir)
        snapshot["harness_use"] = {"s": 2}
        (run_dir / "resume.json").write_text(json.dumps(snapshot))

        args = SimpleNamespace(mark_done=("s", "S_DONE"), force=False)
        assert recover(run, args) == EXIT_OK

        assert load_rotation(root, "rk")["s"] == 9


class TestMarkDoneSavedMap:
    """``--mark-done`` records the saved map's harness, never a rotation pick."""

    def _failed_run(self, build: Any, monkeypatch: Any) -> Any:
        """Run once to a failed attempt, so a resume state and a map exist."""
        from glide.cliparse import EXIT_CONFIG
        from glide.runner_app import execute

        path = build({"s": one_step()})
        write_stage(
            path.parent / "stages",
            "s.md",
            harnesses=[HARNESS_A, HARNESS_B],
            placeholders=["X"],
        )

        def stub_lookup(name: str) -> str:
            """Report every stub binary as installed."""
            return f"/stub/{name}"

        monkeypatch.setattr("glide.runner_app._lookup", lambda: stub_lookup)
        monkeypatch.setattr("glide.invoke.invoke", stub_invoke(fail_steps=["s"]))
        root = path.parent
        pipe = load(path)
        run_dir = root / "rd"
        run_dir.mkdir(exist_ok=True)
        run = Run(pipe, root, {"run_number": 1}, run_dir, root, "rk")
        assert execute(run, SimpleNamespace(fresh=False, customize_harness=False)) == (
            EXIT_CONFIG
        )
        return run

    def test_a_harness_only_edit_is_what_the_ledger_records(
        self, build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The edited id is the harness recorded, with no rotation fallback."""
        run = self._failed_run(build, monkeypatch)
        plan_file = run.run_dir / "harnesses.json"
        edited = json.loads(plan_file.read_text())
        edited["steps"]["s"]["harness"] = HARNESS_B
        plan_file.write_text(json.dumps(edited))

        args = SimpleNamespace(mark_done=("s", "S_DONE"), force=False)
        assert recover(run, args) == EXIT_OK

        record = ledger_of(run.run_dir)["steps"]["s"]
        assert record["harness"] == HARNESS_B

    def test_an_unreadable_map_warns_and_holds_the_last_good(
        self,
        build: Any,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """The sidecar snapshot's harness is recorded, with one warning."""
        run = self._failed_run(build, monkeypatch)
        (run.run_dir / "harnesses.json").write_text("{broken")

        args = SimpleNamespace(mark_done=("s", "S_DONE"), force=False)
        assert recover(run, args) == EXIT_OK

        record = ledger_of(run.run_dir)["steps"]["s"]
        assert record["harness"] == HARNESS_A
        err = capsys.readouterr().err
        assert "holding the last good harness" in err
        assert "harnesses.json" in err


def _drive_once(path: Path, key: str, run_name: str) -> str:
    """Drive one run to completion and report the harness it chose.

    Args:
        path: The pipeline file.
        key: The rotation key to use.
        run_name: The run directory's name, under the pipeline's parent.

    Returns:
        The harness id the run used.
    """
    pipe = load(path)
    root = path.parent
    run_dir = root / run_name
    run_dir.mkdir(exist_ok=True)
    run = Run(pipe, root, {"run_number": 1}, run_dir, root, key)
    plan, _changed = plan_harnesses(run, lookup=always("agy"))
    run.plan = plan
    outcome = drive(run, pipe, stub_invoke({"s": "S_DONE"}))
    assert outcome["state"] == "completed"
    entry = ledger_of(run_dir)["steps"]["s"]
    assert entry["harness"] == plan["steps"]["s"]["harness"]
    return str(entry["harness"])
