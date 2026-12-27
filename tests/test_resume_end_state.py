# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A resume snapshot alone cannot name an end state the run never reached.

Source: ``glide/recovery.py`` (``restore``, the end-state branch) and
``glide/runprep.py`` (``assess``). A resume state that names an end state is
accepted only when a ledger entry that routes to it proves the run got there;
otherwise the run stops with a config error instead of reporting the state as
its result. The resume assessment tells an end state from an unknown step
(regression test for glide issue #243).
"""

from __future__ import annotations

import json
from argparse import Namespace
from pathlib import Path
from typing import Any

import pytest

from builders import HARNESS_A, ledger_of, resume_of, stub_invoke
from glide.authority import load_ledger
from glide.errors import Fail
from glide.jsonio import sha_file, sha_str
from glide.router import drive
from glide.runprep import assess, load_resume
from steps import edge_step, one_step
from test_authority import build_run


def _snapshot(current: str, **extra: Any) -> dict[str, Any]:
    """Build a minimal typed resume snapshot naming *current*."""
    snap: dict[str, Any] = {
        "current": current,
        "outputs": {},
        "visits": {},
        "harness_use": {},
        "prev_step": None,
        "transcript": [],
        "events": [],
    }
    snap.update(extra)
    return snap


class TestResumeEndStateNeedsARoutedLedgerEntry:
    """An end state on resume is proved by the ledger, not by the snapshot."""

    def test_an_end_state_with_no_ledger_entry_is_refused(
        self, build: Any, tmp_path: Path
    ) -> None:
        """A snapshot naming an end state with an empty ledger does not finish."""
        run = build_run(build, {"a": edge_step(A_DONE="b"), "b": one_step()}, tmp_path)
        snapshot = _snapshot("completed")
        (run.run_dir / "resume.json").write_text(json.dumps(snapshot))

        with pytest.raises(Fail, match="no routed ledger entry"):
            drive(run, run.pipe, stub_invoke(), resumed=snapshot)
        assert load_ledger(run.run_dir) is None

    def test_a_ledger_that_routes_elsewhere_does_not_prove_the_end_state(
        self, build: Any, tmp_path: Path
    ) -> None:
        """A proven ledger entry whose route names another step is not enough."""
        run = build_run(build, {"a": edge_step(A_DONE="b"), "b": one_step()}, tmp_path)
        task = run.run_dir / "a-task-r1.md"
        task.write_text("task instructions\n")
        output = "ran the step\nA_DONE abc1\n"
        ledger: dict[str, Any] = {
            "order": ["a"],
            "steps": {
                "a": {
                    "signal": "A_DONE abc1",
                    "harness": HARNESS_A,
                    "authoritative": True,
                    "agent": "Alpha One",
                    "visits": 1,
                    "output_sha256": sha_str(output),
                    "artifacts": {},
                    "task_file": "a-task-r1.md",
                    "task_sha256": sha_file(task),
                    "routed_to": "b",
                }
            },
        }
        (run.run_dir / "ledger.json").write_text(json.dumps(ledger))
        snapshot = _snapshot("completed", outputs={"a": output}, visits={"a": 1})
        (run.run_dir / "resume.json").write_text(json.dumps(snapshot))

        with pytest.raises(Fail, match="no routed ledger entry"):
            drive(run, run.pipe, stub_invoke(), resumed=snapshot)
        assert ledger_of(run.run_dir)["steps"]["a"]["routed_to"] == "b"


class TestResumeEndStateWithLedgerProofStillFinishes:
    """A ledger entry that routes to the end state still finishes the run."""

    def test_a_routed_entry_proves_the_end_state(
        self, build: Any, tmp_path: Path
    ) -> None:
        """The state the last commit recorded on the ledger finishes on resume."""
        steps = {"a": edge_step(A_DONE="completed")}
        run = build_run(build, steps, tmp_path)
        outcome = drive(run, run.pipe, stub_invoke())
        assert outcome["state"] == "completed"
        assert ledger_of(run.run_dir)["steps"]["a"]["routed_to"] == "completed"
        resumed = resume_of(run.run_dir)
        assert resumed["current"] == "completed"

        again = build_run(build, steps, tmp_path)
        second = drive(again, again.pipe, stub_invoke(), resumed)
        assert second["state"] == "completed"


def test_a_resume_at_an_end_state_is_reported_as_ended(
    build: Any, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An edge into an end state leaves a valid snapshot that names it."""
    steps = {"s": edge_step(S_DONE="rejected")}
    run = build_run(build, steps, tmp_path, ends=["rejected"])
    drive(run, run.pipe, stub_invoke({"s": "S_DONE"}))
    assert resume_of(run.run_dir)["current"] == "rejected"
    capsys.readouterr()

    load_resume(run, Namespace(resume=True))

    lines = capsys.readouterr().err.splitlines()
    report = json.loads(next(line for line in lines if "resuming" in line))
    assert report["verdict"] == "ended (at an end state; no step left to run)"


def test_an_unproven_end_state_is_not_reported_as_ended(
    build: Any, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The assessment comes before recovery, so it reads the ledger itself."""
    run = build_run(build, {"a": edge_step(A_DONE="completed")}, tmp_path)
    (run.run_dir / "resume.json").write_text(json.dumps(_snapshot("completed")))

    load_resume(run, Namespace(resume=True))

    lines = capsys.readouterr().err.splitlines()
    report = json.loads(next(line for line in lines if "resuming" in line))
    assert report["verdict"].startswith("unproven (no ledger entry routes")


def test_an_unknown_step_is_still_reported_as_corrupt(
    build: Any, tmp_path: Path
) -> None:
    """A name that is neither a step nor an end state resolves nowhere."""
    run = build_run(build, {"s": edge_step(S_DONE="completed")}, tmp_path)

    assert assess(run, "gone")["verdict"].startswith("corrupt")
