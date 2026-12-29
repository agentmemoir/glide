# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A refused resume names the next action, and a blocked run names its step.

Source: ``glide/resumecheck.py`` (``ledger_routes_to_end``, ``end_verdict``) and
``glide/recovery.py`` (``restore``, ``check_resume_shape``). An end state on resume
is proven by a ledger entry that routes to it at the snapshot's visit count, and each
refusal names ``--from-step STEP`` or ``--fresh`` as the way on. Regression tests for
glide issue #252.
"""

from __future__ import annotations

import json
from argparse import Namespace
from pathlib import Path
from typing import Any

import pytest

from builders import HARNESS_A, ledger_of, resume_of, stub_invoke
from glide.errors import Fail
from glide.jsonio import sha_file, sha_str
from glide.router import drive
from glide.runprep import load_resume
from steps import edge_step, one_step
from test_authority import build_run
from test_resume_end_state import _snapshot


def _write_ledger_entry(
    run: Any, step_id: str, routed_to: str, output: str, visits: int = 1
) -> None:
    """Write a ledger with one completed entry for *step_id*, routed to *routed_to*."""
    task = run.run_dir / f"{step_id}-task-r1.md"
    task.write_text("task instructions\n")
    ledger: dict[str, Any] = {
        "order": [step_id],
        "steps": {
            step_id: {
                "signal": f"{step_id.upper()}_DONE abc1",
                "harness": HARNESS_A,
                "authoritative": True,
                "agent": "Alpha One",
                "visits": visits,
                "output_sha256": sha_str(output),
                "artifacts": {},
                "task_file": task.name,
                "task_sha256": sha_file(task),
                "routed_to": routed_to,
            }
        },
    }
    (run.run_dir / "ledger.json").write_text(json.dumps(ledger))


def _recording(launched: list[str]) -> Any:
    """Return a stub harness that appends each step it launches to *launched*."""
    stub = stub_invoke()

    def invoke(*args: Any, **kwargs: Any) -> Any:
        """Record the step launched, then signal."""
        launched.append(str(kwargs["sid"]))
        return stub(*args, **kwargs)

    return invoke


def _run_dir_files(run_dir: Path) -> dict[str, bytes]:
    """Return the bytes of every file in a run directory, by name."""
    return {
        path.name: path.read_bytes() for path in run_dir.iterdir() if path.is_file()
    }


class TestRefusedResumeNamesTheWayOn:
    """A refused resume says what to run next, writes nothing, and needs the same visit."""

    def test_a_skip_into_an_end_state_is_proven_by_its_ledger_entry(
        self, build: Any, tmp_path: Path
    ) -> None:
        """A skip route into an end state proves the run reached that state."""
        steps = {
            "a": {**edge_step(A_DONE="b"), "skip_when_empty": "completed"},
            "b": one_step(),
        }
        run = build_run(build, steps, tmp_path)
        assert drive(run, run.pipe, stub_invoke())["state"] == "completed"
        assert ledger_of(run.run_dir)["steps"]["a"]["routed_to"] == "completed"

        again = build_run(build, steps, tmp_path)
        second = drive(again, again.pipe, stub_invoke(), resume_of(run.run_dir))
        assert second["state"] == "completed"

    def test_an_entry_routed_to_another_end_state_does_not_prove_this_one(
        self, build: Any, tmp_path: Path
    ) -> None:
        """A resume at one end state is refused when the ledger routes to another."""
        steps = {"a": edge_step(A_DONE="b"), "b": one_step()}
        run = build_run(build, steps, tmp_path, ends=["completed", "rejected"])
        output = "ran the step\nA_DONE abc1\n"
        _write_ledger_entry(run, "a", "rejected", output)
        snapshot = _snapshot("completed", outputs={"a": output}, visits={"a": 1})
        before = _run_dir_files(run.run_dir)

        with pytest.raises(Fail, match="no routed ledger entry.*--from-step.*--fresh"):
            drive(run, run.pipe, stub_invoke(), resumed=snapshot)
        assert _run_dir_files(run.run_dir) == before

    def test_an_entry_left_by_an_earlier_visit_does_not_prove_the_end_state(
        self, build: Any, tmp_path: Path
    ) -> None:
        """The entry must record the visit count the snapshot holds for its step."""
        steps = {"a": edge_step(A_DONE="completed")}
        run = build_run(build, steps, tmp_path)
        output = "ran the step\nA_DONE abc1\n"
        _write_ledger_entry(run, "a", "completed", output, visits=1)
        snapshot = _snapshot("completed", outputs={"a": output}, visits={"a": 2})
        before = _run_dir_files(run.run_dir)

        with pytest.raises(Fail, match="no routed ledger entry.*--from-step.*--fresh"):
            drive(run, run.pipe, stub_invoke(), resumed=snapshot)
        assert _run_dir_files(run.run_dir) == before

    def test_the_assessment_reads_an_earlier_visit_entry_as_unproven(
        self, build: Any, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """The advice and the refusal agree on an entry from an earlier visit."""
        steps = {"a": edge_step(A_DONE="completed")}
        run = build_run(build, steps, tmp_path)
        output = "ran the step\nA_DONE abc1\n"
        _write_ledger_entry(run, "a", "completed", output, visits=1)
        snapshot = _snapshot("completed", outputs={"a": output}, visits={"a": 2})
        (run.run_dir / "resume.json").write_text(json.dumps(snapshot))
        capsys.readouterr()

        load_resume(run, Namespace(resume=True))

        lines = capsys.readouterr().err.splitlines()
        report = json.loads(next(line for line in lines if "resuming" in line))
        assert report["verdict"].startswith("unproven (no ledger entry routes")

    def test_a_snapshot_naming_no_known_step_says_to_start_fresh(
        self, build: Any, tmp_path: Path
    ) -> None:
        """A resume file that names no step or end state is refused with --fresh."""
        run = build_run(build, {"a": edge_step(A_DONE="completed")}, tmp_path)
        (run.run_dir / "resume.json").write_text(json.dumps(_snapshot("gone")))
        before = _run_dir_files(run.run_dir)

        with pytest.raises(Fail, match="names no known step.*--fresh"):
            load_resume(run, Namespace(resume=True))
        assert _run_dir_files(run.run_dir) == before

    def test_a_snapshot_the_engine_cannot_place_says_to_start_fresh(
        self, build: Any, tmp_path: Path
    ) -> None:
        """The routing loop refuses a snapshot that resolves nowhere, with --fresh."""
        run = build_run(build, {"a": edge_step(A_DONE="completed")}, tmp_path)
        before = _run_dir_files(run.run_dir)

        with pytest.raises(Fail, match="resolves nowhere.*--fresh"):
            drive(run, run.pipe, stub_invoke(), resumed=_snapshot("gone"))
        assert _run_dir_files(run.run_dir) == before

    def test_a_ledger_route_to_nothing_says_to_run_the_step_again(
        self, build: Any, tmp_path: Path
    ) -> None:
        """A completed step whose ledger route names no step or end names --from-step."""
        steps = {"a": edge_step(A_DONE="completed")}
        run = build_run(build, steps, tmp_path)
        output = "ran the step\nA_DONE abc1\n"
        _write_ledger_entry(run, "a", "gone", output)
        task = run.run_dir / "a-task-r1.md"
        snapshot = _snapshot(
            "a",
            outputs={"a": output},
            visits={"a": 1},
            task_file=task.name,
            task_sha256=sha_file(task),
        )
        before = _run_dir_files(run.run_dir)

        with pytest.raises(Fail, match="no valid route.*--from-step a.*--fresh"):
            drive(run, run.pipe, stub_invoke(), resumed=snapshot)
        assert _run_dir_files(run.run_dir) == before

        (run.run_dir / "resume.json").write_text(json.dumps(snapshot))
        again = build_run(build, steps, tmp_path)
        resumed = load_resume(again, Namespace(resume=False, from_step="a"))
        launched: list[str] = []
        drive(again, again.pipe, _recording(launched), resumed)
        assert launched == ["a"]


class TestBlockedRunNamesTheStepToRun:
    """A run directory that names blocked says which step to run to go on."""

    def _blocked_run(self, build: Any, tmp_path: Path) -> tuple[Any, dict[str, Any]]:
        """Return a run whose ledger routes step a to blocked, and its resume state."""
        run = build_run(
            build,
            {"a": edge_step(A_DONE="blocked")},
            tmp_path,
            ends=["completed", "blocked"],
        )
        output = "ran the step\nA_DONE abc1\n"
        _write_ledger_entry(run, "a", "blocked", output)
        snapshot = _snapshot("blocked", outputs={"a": output}, visits={"a": 1})
        (run.run_dir / "resume.json").write_text(json.dumps(snapshot))
        return run, snapshot

    def test_the_assessment_names_the_step_for_from_step(
        self, build: Any, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """The resume assessment names the step that ended the run blocked."""
        run, _ = self._blocked_run(build, tmp_path)
        capsys.readouterr()

        load_resume(run, Namespace(resume=True))

        lines = capsys.readouterr().err.splitlines()
        report = json.loads(next(line for line in lines if "resuming" in line))
        assert report["verdict"] == "blocked (run with --from-step a to run it again)"

    def test_from_step_runs_the_named_step(self, build: Any, tmp_path: Path) -> None:
        """A plain resume answers blocked, and --from-step a runs step a."""
        run, snapshot = self._blocked_run(build, tmp_path)
        plain = drive(run, run.pipe, stub_invoke(), resumed=snapshot)
        assert plain["state"] == "blocked"

        again = build_run(
            build,
            {"a": edge_step(A_DONE="blocked")},
            tmp_path,
            ends=["completed", "blocked"],
        )
        resumed = load_resume(again, Namespace(resume=False, from_step="a"))
        launched: list[str] = []
        drive(again, again.pipe, _recording(launched), resumed)
        assert launched == ["a"]
