# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A run goes on at a step only when each step before it has a completion record.

Source: ``glide/dominate.py`` (``require_predecessors``) and its callers in
``runprep.py``, ``markdone.py``, ``journalproof.py`` and ``recovery.py``. The rule
counts only the steps that every path passes. A refusal starts no harness, leaves the
ledger and the resume state as they were, and names the step to go on from.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from builders import ledger_of, resume_of, stub_invoke
from conftest import run_args, stub_engine
from glide.commit import read_pending
from glide.planstore import save_plan
from glide.router import drive
from glide.runner_app import execute
from steps import edge_step, one_step
from test_authority import build_run
from test_journal_in_ledger import _crash_before_resume

CHAIN = {"a": edge_step(A_DONE="b"), "b": edge_step(B_DONE="c"), "c": one_step()}
SHORT = {"a": edge_step(A_DONE="c"), "c": one_step()}


def _blocked_at(build: Any, tmp_path: Path, steps: dict[str, Any], step: str) -> Path:
    """Run until `step` answers with a blocked signal, and return the run directory."""
    run = build_run(build, steps, tmp_path)
    answers = {step: f"{step.upper()}_BLOCKED"}
    assert drive(run, run.pipe, stub_invoke(answers))["state"] == "blocked"
    return _saved(run)


def _saved(run: Any) -> Path:
    """Save the harness map, as the command line does, and return the directory."""
    save_plan(run.run_dir, run.plan)
    return Path(run.run_dir)


def _change_resume(run_dir: Path, **fields: Any) -> None:
    """Replace fields of the resume state."""
    state = {**resume_of(run_dir), **fields}
    (run_dir / "resume.json").write_text(json.dumps(state))


def _records(run_dir: Path) -> dict[str, bytes]:
    """Return the ledger, resume state and run logs, by name."""
    paths = [run_dir / "ledger.json", run_dir / "resume.json", *run_dir.glob("*.log")]
    return {path.name: path.read_bytes() for path in paths if path.exists()}


class Commands:
    """Runs glide over one run directory, with every harness call counted."""

    def __init__(
        self,
        build: Any,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """Stub the harness, and keep the fixtures."""
        self.build, self.tmp_path, self.capsys = build, tmp_path, capsys
        self.started = stub_engine(monkeypatch)

    def run(self, steps: dict[str, Any], **args: Any) -> tuple[int, dict[str, Any]]:
        """Return the exit code and the payload of one command."""
        run = build_run(self.build, steps, self.tmp_path)
        self.capsys.readouterr()
        code = execute(run, run_args(**args))
        return code, json.loads(self.capsys.readouterr().out)

    def refused(self, steps: dict[str, Any], missing: str, **args: Any) -> None:
        """Check that a command stops on `missing` and changes no record."""
        run_dir = self.tmp_path / "rd"
        before = _records(run_dir)
        code, payload = self.run(steps, **args)
        assert code == 2
        assert f"unproven predecessors ['{missing}']" in str(payload)
        assert f"--from-step {missing}" in str(payload)
        assert self.started == []
        assert _records(run_dir) == before


@pytest.fixture
def commands(
    build: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> Commands:
    """Return the command runner of this test."""
    return Commands(build, tmp_path, monkeypatch, capsys)


@pytest.mark.parametrize(
    "args",
    [{}, {"resume": True}, {"from_step": "c"}],
    ids=["plain", "resume", "from-step"],
)
def test_a_resume_needs_a_record_of_each_step_before_it(
    commands: Commands, build: Any, tmp_path: Path, args: dict[str, Any]
) -> None:
    """The run is to go on at `c`, and `b` has no record. `--from-step b` goes on."""
    run_dir = _blocked_at(build, tmp_path, CHAIN, "b")
    _change_resume(run_dir, current="c")

    commands.refused(CHAIN, "b", **args)

    assert commands.run(CHAIN, from_step="b")[0] == 0
    assert set(ledger_of(run_dir)["steps"]) == {"a", "b", "c"}


def test_the_message_names_the_earliest_missing_step(
    commands: Commands, build: Any, tmp_path: Path
) -> None:
    """With two records missing, the step to go on from is the first of them."""
    steps = {"z": edge_step(Z_DONE="y"), "y": edge_step(Y_DONE="c"), "c": one_step()}
    run_dir = _blocked_at(build, tmp_path, steps, "z")
    _change_resume(run_dir, current="c")

    code, payload = commands.run(steps)

    assert code == 2
    assert "unproven predecessors ['y', 'z']" in str(payload)
    assert "--from-step z" in str(payload)


def test_mark_done_needs_a_record_of_each_step_before_it(
    commands: Commands, build: Any, tmp_path: Path
) -> None:
    """The named step is not recorded, and its run log gets no signal line."""
    run_dir = _blocked_at(build, tmp_path, CHAIN, "b")
    _change_resume(run_dir, current="c")
    (run_dir / "c-task-r1.md").write_text("Do the work.\n")
    (run_dir / "c-task-r1.log").write_text("work\n")

    commands.refused(CHAIN, "b", mark_done=["c", "C_DONE"], force=True)


def test_a_repair_marker_needs_a_record_of_each_step_before_its_step(
    commands: Commands, build: Any, tmp_path: Path
) -> None:
    """The marker names `c` while the run is at `b`."""
    run_dir = _blocked_at(build, tmp_path, CHAIN, "b")
    marker = run_dir / "repair.json"
    marker.write_text(json.dumps({"step": "c", "status": "failed"}))

    commands.refused(CHAIN, "b")

    assert commands.run(CHAIN, from_step="b")[0] == 0


def test_a_ledger_route_needs_a_record_of_each_step_before_its_target(
    commands: Commands, build: Any, tmp_path: Path
) -> None:
    """The entry of `a` routes to `c`, and the pipeline now has `b` between them."""
    run_dir = _blocked_at(build, tmp_path, SHORT, "c")
    entry = ledger_of(run_dir)["steps"]["a"]
    named = {key: entry[key] for key in ("task_file", "task_sha256")}
    _change_resume(run_dir, current="a", **named)

    commands.refused(CHAIN, "b")

    assert commands.run(CHAIN, from_step="b")[0] == 0


def test_a_journal_needs_a_record_of_each_step_before_its_target(
    commands: Commands, build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The journal of `a` routes to `c`, past the new step `b`, and is kept."""
    run = build_run(build, SHORT, tmp_path)
    _crash_before_resume(monkeypatch, lambda: drive(run, run.pipe, stub_invoke()))
    run_dir = _saved(run)

    commands.refused(CHAIN, "b")

    assert read_pending(run_dir) is not None
    assert commands.run(CHAIN, from_step="b")[0] == 0


def test_a_journal_with_no_resume_state_needs_the_records_before_its_step(
    commands: Commands, build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The pipeline now starts at `z`. `--fresh` is the way on without a state."""
    run = build_run(build, SHORT, tmp_path)
    _crash_before_resume(monkeypatch, lambda: drive(run, run.pipe, stub_invoke()))
    (_saved(run) / "resume.json").unlink()
    steps = {"z": edge_step(Z_DONE="a"), **SHORT}

    commands.refused(steps, "z")

    assert commands.run(steps, fresh=True)[0] == 0


def test_a_resume_after_the_pipeline_gained_an_earlier_step(
    commands: Commands, build: Any, tmp_path: Path
) -> None:
    """The new step has no record, so the run goes on from it."""
    run_dir = _blocked_at(build, tmp_path, SHORT, "c")

    commands.refused(CHAIN, "b")

    assert commands.run(CHAIN, from_step="b")[0] == 0
    assert set(ledger_of(run_dir)["steps"]) == {"a", "b", "c"}


def test_a_step_that_some_path_passes_by_needs_no_record(
    commands: Commands, build: Any, tmp_path: Path
) -> None:
    """`a` can route to `c` directly, so `b` is not required."""
    steps = {**CHAIN, "a": edge_step(A_SKIP="c", A_DONE="b")}
    run = build_run(build, steps, tmp_path)
    drive(run, run.pipe, stub_invoke({"a": "A_SKIP", "c": "C_BLOCKED"}))
    run_dir = _saved(run)

    assert commands.run(steps)[0] == 0
    assert set(ledger_of(run_dir)["steps"]) == {"a", "c"}


def test_a_resume_inside_a_loop_goes_on(
    commands: Commands, build: Any, tmp_path: Path
) -> None:
    """`b` sent the run back to `a`, and the second visit of `a` was blocked."""
    steps = {**CHAIN, "b": edge_step(B_AGAIN="a", B_DONE="c")}
    steps = {sid: {**step, "max_rounds": 5} for sid, step in steps.items()}
    run = build_run(build, steps, tmp_path)

    def invoke(*args: Any, **kwargs: Any) -> Any:
        """Send the run back once, then block."""
        a = "A_BLOCKED" if run.visits["a"] == 2 else "A_DONE"
        return stub_invoke({"a": a, "b": "B_AGAIN"})(*args, **kwargs)

    assert drive(run, run.pipe, invoke)["state"] == "blocked"
    run_dir = _saved(run)
    assert resume_of(run_dir)["current"] == "a"

    assert commands.run(steps)[0] == 0
    assert set(ledger_of(run_dir)["steps"]) == {"a", "b", "c"}
