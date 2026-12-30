# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The resume assessment says no more than the run's records support.

Source: ``glide/resumecheck.py`` (``settled_verdict``). Regression tests for glide
issue #269: a resume with a pending crash journal printed ``ended`` before recovery
refused it, and a step the ledger proves complete was called ``fresh``.
"""

from __future__ import annotations

import json
import subprocess
from argparse import Namespace
from pathlib import Path
from typing import Any

import pytest

from builders import HARNESS_A, resume_of, stub_invoke
from glide.errors import Fail
from glide.jsonio import sha_file, sha_str
from glide.router import drive
from glide.run import Run
from glide.runprep import load_resume
from steps import edge_step, one_step
from test_authority import build_run

OUTPUT = "ran the step\nA_DONE\n"


def _verdict(run: Run, capsys: pytest.CaptureFixture[str], **flags: Any) -> str:
    """Load the resume state and return the verdict it reports."""
    capsys.readouterr()
    load_resume(run, Namespace(resume=True, **flags))
    lines = capsys.readouterr().err.splitlines()
    report = json.loads(next(line for line in lines if "resuming" in line))
    return str(report["verdict"])


def _journal(run_dir: Path, step: str, resume_after: dict[str, Any]) -> None:
    """Leave a crash journal for *step* that writes *resume_after* last."""
    record = {
        "version": 1,
        "kind": "advance",
        "step": step,
        "signal": "A_DONE",
        "harness": HARNESS_A,
        "task_file": f"{step}-task-r1.md",
        "resume_after": resume_after,
    }
    (run_dir / ".pending-commit.json").write_text(json.dumps(record))


def test_a_pending_journal_is_not_reported_as_ended(
    build: Any, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Recovery has the last word, and may refuse the journal."""
    steps = {"s": edge_step(S_DONE="completed")}
    run = build_run(build, steps, tmp_path)
    drive(run, run.pipe, stub_invoke())
    _journal(run.run_dir, "gone", resume_of(run.run_dir))

    assert _verdict(run, capsys).startswith("pending")
    with pytest.raises(Fail, match="unknown step"):
        drive(run, run.pipe, stub_invoke(), resumed=resume_of(run.run_dir))


def test_a_pending_journal_is_not_reported_as_fresh(
    build: Any, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A journal that replays routes past the step without running it."""
    run = build_run(build, {"a": one_step()}, tmp_path)
    (run.run_dir / "resume.json").write_text('{"current": "a"}')
    _journal(run.run_dir, "a", {"current": "a"})

    assert _verdict(run, capsys).startswith("pending")


def _completed_step(build: Any, tmp_path: Path) -> Run:
    """Return a run whose ledger proves the step the resume state names."""
    run = build_run(build, {"a": edge_step(A_DONE="b"), "b": one_step()}, tmp_path)
    task = run.run_dir / "a-task-r1.md"
    task.write_text("task instructions\n")
    entry: dict[str, Any] = {
        "signal": "A_DONE",
        "harness": HARNESS_A,
        "authoritative": True,
        "agent": "Alpha One",
        "visits": 1,
        "output_sha256": sha_str(OUTPUT),
        "artifacts": {},
        "task_file": task.name,
        "task_sha256": sha_file(task),
        "routed_to": "b",
    }
    ledger: dict[str, Any] = {"order": ["a"], "steps": {"a": entry}}
    (run.run_dir / "ledger.json").write_text(json.dumps(ledger))
    resume = {
        "current": "a",
        "outputs": {"a": OUTPUT},
        "visits": {"a": 1},
        "task_file": task.name,
        "task_sha256": sha_file(task),
    }
    (run.run_dir / "resume.json").write_text(json.dumps(resume))
    return run


def test_a_step_the_ledger_proves_is_reported_as_complete(
    build: Any, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The verdict agrees with what the resume then does: step ``a`` does not run."""
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)  # a clean tree
    run = _completed_step(build, tmp_path)

    # Naming a step means running it, whatever the ledger records.
    assert _verdict(run, capsys, from_step="a").startswith("fresh")
    assert _verdict(run, capsys).startswith("complete")
    outcome = drive(run, run.pipe, stub_invoke(), resumed=resume_of(run.run_dir))

    assert [event["step"] for event in outcome["events"]] == ["b"]
