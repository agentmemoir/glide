# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A crash of the ``--from-step`` rerun visit keeps that visit's cap exemption.

Sources: ``glide/routelog.py`` (the pre-invocation resume state names the exempt
visit), ``glide/recovery.py`` (a resume restores it before the crash journal is
checked) and ``glide/runprep.py`` (only ``--from-step`` names a rerun). Regression
tests for glide issue #208.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from builders import ledger_of, resume_of, stub_invoke
from glide.commit import read_pending
from glide.errors import Fail
from glide.markdone import mark_done
from glide.router import drive
from glide.runprep import load_resume, rebase_on_step
from test_resume_capped_repair import Crash, capped_run, crash, resumes

# `b` routes to `c`. With one round, a rerun of `b` is at its cap.
CHAIN = {
    "b": {
        "record_as": "B",
        "bindings": {"X": "work"},
        "on_exhausted": "rejected",
        "when": {"B_DONE": "c"},
    },
    "c": {"record_as": "C", "bindings": {"X": "work"}, "end": "completed"},
}


def _rerun_b_until(
    build: Any, root: Path, monkeypatch: pytest.MonkeyPatch, target: str
) -> Path:
    """Rerun `b` at its cap with ``--from-step`` and stop at ``target``.

    Returns:
        The run directory.
    """
    run = capped_run(build, root, CHAIN, 1)
    blocked = drive(run, run.pipe, stub_invoke({"c": "C_BLOCKED"}))
    assert blocked["state"] == "blocked"
    resumed = resume_of(run.run_dir)
    rebase_on_step(run, resumed, "b")
    invoke = crash if target == "invoke" else stub_invoke()
    with monkeypatch.context() as patch:
        if target != "invoke":
            patch.setattr(target, crash)
        with pytest.raises(Crash):
            drive(run, run.pipe, invoke, resumed)
    return Path(run.run_dir)


@pytest.mark.parametrize(
    "boundary, journal",
    [("glide.router.commit", False), ("glide.routelog.apply_pending", True)],
    ids=["before-journal", "after-journal"],
)
def test_a_crashed_from_step_rerun_keeps_its_exemption(
    build: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    boundary: str,
    journal: bool,
) -> None:
    """Trigger 2: the rerun visit of `b` routes to `c`, and the run finishes."""
    run_dir = _rerun_b_until(build, tmp_path, monkeypatch, boundary)
    assert (read_pending(run_dir) is not None) == journal
    assert resume_of(run_dir)["rerun_visit"] == {"step": "b", "visit": 2}

    states, ran = resumes(build, tmp_path, CHAIN, 1)

    assert states[-1] == "completed"
    assert states.count("repair_pending") <= 1
    assert ran == ["c"]
    assert ledger_of(run_dir)["steps"]["b"]["routed_to"] == "c"


def test_the_saved_rerun_mark_exempts_no_later_visit(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A rerun that stopped inside its harness runs again as a capped visit."""
    run_dir = _rerun_b_until(build, tmp_path, monkeypatch, "invoke")
    assert resume_of(run_dir)["rerun_visit"] == {"step": "b", "visit": 2}

    states, ran = resumes(build, tmp_path, CHAIN, 1)

    assert (states, ran) == (["rejected"], ["b"])


def test_a_resume_state_without_the_rerun_mark_still_loads(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without the mark the visit has no exemption, and the run still finishes."""
    run_dir = _rerun_b_until(build, tmp_path, monkeypatch, "glide.router.commit")
    saved = resume_of(run_dir)
    del saved["rerun_visit"]
    (run_dir / "resume.json").write_text(json.dumps(saved))

    states, ran = resumes(build, tmp_path, CHAIN, 1)

    assert (states, ran) == (["repair_pending", "rejected"], [])


def test_mark_done_without_force_still_refuses_at_the_cap(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The operator command keeps its refusal; only ``--force`` passes the cap."""
    run_dir = _rerun_b_until(build, tmp_path, monkeypatch, "glide.router.commit")
    run = capped_run(build, tmp_path, CHAIN, 1)
    signal = (run_dir / "b-task-r2.log").read_text().splitlines()[-1]

    with pytest.raises(Fail, match=r"is at max_rounds \(1\)"):
        mark_done(run, "b", signal)
    assert ledger_of(run_dir)["steps"]["b"]["visits"] == 1


def test_a_rerun_named_by_the_resume_file_is_not_taken(
    build: Any, tmp_path: Path
) -> None:
    """Only ``--from-step`` names a rerun; the key in the file is dropped on load."""
    run = capped_run(build, tmp_path, CHAIN, 1)
    assert drive(run, run.pipe, stub_invoke({"c": "C_BLOCKED"}))["state"] == "blocked"
    saved = {**resume_of(run.run_dir), "rerun": "c"}
    (run.run_dir / "resume.json").write_text(json.dumps(saved))

    plain = load_resume(run, SimpleNamespace(resume=True, from_step=None, fresh=False))
    named = load_resume(run, SimpleNamespace(resume=True, from_step="b", fresh=False))

    assert plain is not None and "rerun" not in plain
    assert named is not None and named["rerun"] == "b"


def test_a_repair_cut_before_its_rewind_does_not_run_the_step_again(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The repaired rerun visit is in the ledger, so the run goes on at `c`."""
    run_dir = _rerun_b_until(build, tmp_path, monkeypatch, "glide.router.commit")
    run = capped_run(build, tmp_path, CHAIN, 1)
    with monkeypatch.context() as patch:
        patch.setattr("glide.repair._rewind_resume", crash)
        with pytest.raises(Crash):
            drive(run, run.pipe, stub_invoke(), resume_of(run_dir))
    assert resume_of(run_dir)["current"] == "c"

    states, ran = resumes(build, tmp_path, CHAIN, 1)

    assert (states, ran) == (["completed"], ["c"])


@pytest.mark.parametrize(
    "mark",
    [{"step": "b", "visit": 1}, {"step": "c", "visit": 2}, "b", 2],
    ids=["other-visit", "other-step", "step-only", "visit-only"],
)
def test_a_rerun_mark_for_another_visit_exempts_nothing(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mark: object
) -> None:
    """The mark counts only when both its step and its visit are the run's own."""
    run_dir = _rerun_b_until(build, tmp_path, monkeypatch, "glide.router.commit")
    saved = {**resume_of(run_dir), "rerun_visit": mark}
    (run_dir / "resume.json").write_text(json.dumps(saved))

    states, ran = resumes(build, tmp_path, CHAIN, 1)

    assert (states, ran) == (["repair_pending", "rejected"], [])


def test_a_repeated_from_step_replays_the_journal_of_the_crashed_rerun(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Naming the step again does not run the recorded visit a second time."""
    run_dir = _rerun_b_until(
        build, tmp_path, monkeypatch, "glide.routelog.apply_pending"
    )
    run = capped_run(build, tmp_path, CHAIN, 1)
    resumed = resume_of(run_dir)
    rebase_on_step(run, resumed, "b")
    ran: list[str] = []
    stub = stub_invoke()

    def invoke(*args: Any, **kwargs: Any) -> Any:
        """Note the step, then answer as the stub does."""
        ran.append(str(kwargs.get("sid")))
        return stub(*args, **kwargs)

    outcome = drive(run, run.pipe, invoke, resumed)

    assert (outcome["state"], ran) == ("completed", ["c"])
    assert ledger_of(run_dir)["steps"]["b"]["routed_to"] == "c"


def test_a_resume_state_with_no_visit_count_is_repaired(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A step missing from ``visits`` counts as not yet at its cap."""
    run_dir = _rerun_b_until(build, tmp_path, monkeypatch, "glide.router.commit")
    saved = resume_of(run_dir)
    del saved["visits"]["b"]
    (run_dir / "resume.json").write_text(json.dumps(saved))

    states, ran = resumes(build, tmp_path, CHAIN, 1)

    assert (states, ran) == (["repair_pending", "completed"], ["c"])
