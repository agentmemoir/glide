# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A ``--from-step`` rerun that did not finish keeps its cap exemption on a resume.

Sources: ``glide/recovery.py`` (a resume restores the exemption, and drops it once
the visit is recorded), ``glide/router.py`` (a blocked visit keeps it) and
``glide/routedecide.py`` (the cap error names the ways on). Regression tests for
glide issues #211 and #238.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from builders import ledger_of, resume_of, stub_invoke
from glide.commit import clear_pending, read_pending
from glide.errors import Fail
from glide.jsonio import write_json_atomic
from glide.markdone import mark_done
from glide.router import drive
from glide.runprep import rebase_on_step
from test_authority import build_run
from test_resume_capped_repair import LOOP, Crash, capped_run, crash, resumes
from test_resume_rerun_visit import CHAIN, _rerun_b_until


@pytest.mark.parametrize("stops", [1, 2])
def test_a_plain_resume_finishes_an_interrupted_rerun(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stops: int
) -> None:
    """The rerun of `b` stopped inside its harness runs again and routes to `c`."""
    run_dir = _rerun_b_until(build, tmp_path, monkeypatch, "invoke")
    for _ in range(stops - 1):
        run = capped_run(build, tmp_path, CHAIN, 1)
        with pytest.raises(Crash):
            drive(run, run.pipe, crash, resume_of(run_dir))

    assert resumes(build, tmp_path, CHAIN, 1) == (["completed"], ["b", "c"])


def test_a_rerun_with_a_changed_task_file_keeps_its_exemption(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The step starts from scratch, and it is still the visit that was named."""
    run_dir = _rerun_b_until(build, tmp_path, monkeypatch, "invoke")
    (run_dir / "b-task-r2.md").write_text("changed\n")

    assert resumes(build, tmp_path, CHAIN, 1) == (["completed"], ["b", "c"])


def test_a_blocked_rerun_keeps_its_exemption(build: Any, tmp_path: Path) -> None:
    """A blocked visit consumes nothing, so the resume after it is not capped."""
    run = capped_run(build, tmp_path, CHAIN, 1)
    drive(run, run.pipe, stub_invoke({"c": "C_BLOCKED"}))
    resumed = resume_of(run.run_dir)
    rebase_on_step(run, resumed, "b")
    outcome = drive(run, run.pipe, stub_invoke({"b": "B_BLOCKED"}), resumed)
    assert outcome["state"] == "blocked"

    assert resumes(build, tmp_path, CHAIN, 1) == (["completed"], ["b", "c"])


@pytest.mark.parametrize("boundary", ["glide.router.commit", "invoke"])
def test_a_blocked_mark_done_keeps_the_exemption(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, boundary: str
) -> None:
    """The operator's blocked signal leaves the rerun visit open (issue #238)."""
    run_dir = _rerun_b_until(build, tmp_path, monkeypatch, boundary)
    run = capped_run(build, tmp_path, CHAIN, 1)
    assert mark_done(run, "b", "B_BLOCKED why")["state"] == "blocked"
    assert resume_of(run_dir)["rerun_visit"] == {"step": "b", "visit": 2}

    assert resumes(build, tmp_path, CHAIN, 1) == (["completed"], ["b", "c"])


@pytest.mark.parametrize(
    ("boundary", "replayed"),
    [("write_pending", False), ("apply_pending", False), ("clear_pending", True)],
)
def test_a_crashed_blocked_mark_done_keeps_the_exemption(
    build: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    boundary: str,
    replayed: bool,
) -> None:
    """The operator's blocked record stops part way; the rerun is still not capped.

    A blocked journal the ledger does not hold is dropped, so the step runs again.
    """
    _rerun_b_until(build, tmp_path, monkeypatch, "invoke")
    run = capped_run(build, tmp_path, CHAIN, 1)
    with monkeypatch.context() as patch:
        patch.setattr(f"glide.routelog.{boundary}", crash)
        with pytest.raises(Crash):
            mark_done(run, "b", "B_BLOCKED why")
    if replayed:
        assert resumes(build, tmp_path, CHAIN, 1) == (["blocked"], [])

    assert resumes(build, tmp_path, CHAIN, 1) == (["completed"], ["b", "c"])


def test_a_done_mark_done_into_a_blocked_end_ends_the_exemption(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`blocked` can be a declared end, and a done signal records the visit."""
    steps = {"b": {**CHAIN["b"], "when": {"B_DONE": "blocked"}}}
    ends = ["blocked", "rejected"]
    run = build_run(build, steps, tmp_path, ends=ends, extra="default_rounds: 1\n")
    drive(run, run.pipe, stub_invoke({"b": "B_BLOCKED"}))
    resumed = resume_of(run.run_dir)
    rebase_on_step(run, resumed, "b")
    with pytest.raises(Crash):
        drive(run, run.pipe, crash, resumed)
    assert resume_of(run.run_dir)["rerun_visit"] == {"step": "b", "visit": 2}

    assert mark_done(run, "b", "B_DONE")["state"] == "blocked"

    assert "rerun_visit" not in resume_of(run.run_dir)


def test_mark_done_ignores_a_rerun_visit_with_no_visit_count(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A null visit does not match a step that has no recorded visit."""
    run_dir = _rerun_b_until(build, tmp_path, monkeypatch, "invoke")
    saved = resume_of(run_dir)
    del saved["visits"]["b"]
    saved["rerun_visit"] = {"step": "b", "visit": None}
    (run_dir / "resume.json").write_text(json.dumps(saved))
    run = capped_run(build, tmp_path, CHAIN, 1)

    assert mark_done(run, "b", "B_BLOCKED why")["state"] == "blocked"
    assert "rerun_visit" not in resume_of(run_dir)


def test_a_rerun_the_ledger_proves_complete_ends_its_exemption(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With the journal gone, the ledger proves the visit; the next one is capped."""
    run = capped_run(build, tmp_path, LOOP, 1)
    drive(run, run.pipe, stub_invoke({"loop": "LOOP_BLOCKED"}))
    resumed = resume_of(run.run_dir)
    rebase_on_step(run, resumed, "loop")

    def stop_at_resume(path: Path, payload: Any, **kwargs: Any) -> None:
        """Let the journal reach the disk, and stop before the resume state."""
        if path.name == "resume.json":
            raise Crash
        write_json_atomic(path, payload, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr("glide.commit.write_json_atomic", stop_at_resume)
        with pytest.raises(Crash):
            drive(run, run.pipe, stub_invoke(), resumed)
    journal = read_pending(run.run_dir)
    assert journal is not None
    saved = {**resume_of(run.run_dir), "outputs": journal["resume_after"]["outputs"]}
    assert saved["rerun_visit"] == {"step": "loop", "visit": 2}
    (run.run_dir / "resume.json").write_text(json.dumps(saved))
    clear_pending(run.run_dir)

    assert resumes(build, tmp_path, LOOP, 1) == (["rejected"], ["loop"])


def _stop_after_the_ledger(
    patch: pytest.MonkeyPatch, step_under_crash: Callable[[], object]
) -> None:
    """Run a commit that reaches the ledger and stops before the resume state."""

    def stop_at_resume(path: Path, payload: Any, **kwargs: Any) -> None:
        """Write every file of the commit but ``resume.json``."""
        if path.name == "resume.json":
            raise Crash
        write_json_atomic(path, payload, **kwargs)

    with patch.context() as scoped:
        scoped.setattr("glide.commit.write_json_atomic", stop_at_resume)
        with pytest.raises(Crash):
            step_under_crash()


@pytest.mark.parametrize(
    "commit, lost, state, ran",
    [
        ("loop", True, "rejected", ["b"]),
        ("repair", True, "rejected", ["b"]),
        ("blocked", True, "completed", ["b", "c"]),
        ("loop", False, "completed", ["c"]),
        ("repair", False, "completed", ["c"]),
        ("blocked", False, "completed", ["b", "c"]),
    ],
)
def test_a_crash_after_the_ledger_write_keeps_only_a_blocked_exemption(
    build: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    commit: str,
    lost: bool,
    state: str,
    ran: list[str],
) -> None:
    """A recorded visit is over on the next resume, unless it ended blocked (#251).

    The crash leaves ``resume.json`` from before the visit, which still names it as
    the rerun's. The commit is the routing loop's, an automatic repair's, or a
    blocked ``--mark-done``. The journal is replayed, or lost: then a run log with no
    signal left makes `b` run again.
    """
    run = capped_run(build, tmp_path, CHAIN, 1)
    drive(run, run.pipe, stub_invoke({"c": "C_BLOCKED"}))
    resumed = resume_of(run.run_dir)
    rebase_on_step(run, resumed, "b")
    if commit == "loop":
        _stop_after_the_ledger(
            monkeypatch, lambda: drive(run, run.pipe, stub_invoke(), resumed)
        )
    else:
        with monkeypatch.context() as patch:
            patch.setattr("glide.router.commit", crash)
            with pytest.raises(Crash):
                drive(run, run.pipe, stub_invoke(), resumed)
        again = capped_run(build, tmp_path, CHAIN, 1)
        _stop_after_the_ledger(
            monkeypatch,
            (lambda: drive(again, again.pipe, crash, resume_of(run.run_dir)))
            if commit == "repair"
            else (lambda: mark_done(again, "b", "B_BLOCKED why")),
        )
    assert ledger_of(run.run_dir)["steps"]["b"]["visits"] == 2
    assert resume_of(run.run_dir)["rerun_visit"] == {"step": "b", "visit": 2}
    if lost:
        clear_pending(run.run_dir)
        (run.run_dir / "b-task-r2.log").write_text("no signal\n")
    elif commit == "blocked":
        replayed = capped_run(build, tmp_path, CHAIN, 1)
        outcome = drive(replayed, replayed.pipe, crash, resume_of(run.run_dir))
        assert outcome["state"] == "blocked"

    assert resumes(build, tmp_path, CHAIN, 1) == ([state], ran)


@pytest.mark.parametrize("journal, ran", [(False, ["loop", "loop"]), (True, ["loop"])])
def test_the_visit_after_the_rerun_is_capped(
    build: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    journal: bool,
    ran: list[str],
) -> None:
    """`loop` routes to itself; the exemption ends when the named visit is recorded."""
    run = capped_run(build, tmp_path, LOOP, 1)
    drive(run, run.pipe, stub_invoke({"loop": "LOOP_BLOCKED"}))
    resumed = resume_of(run.run_dir)
    rebase_on_step(run, resumed, "loop")
    with monkeypatch.context() as patch:
        if journal:
            patch.setattr("glide.routelog.apply_pending", crash)
        with pytest.raises(Crash):
            drive(run, run.pipe, stub_invoke() if journal else crash, resumed)
    assert (read_pending(run.run_dir) is not None) == journal

    assert resumes(build, tmp_path, LOOP, 1) == (["rejected"], ran)


def test_a_replayed_journal_of_the_named_step_ends_the_exemption(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`--from-step` replays the journal of `loop`, and the next visit is capped."""
    run = capped_run(build, tmp_path, LOOP, 1)
    drive(run, run.pipe, stub_invoke({"loop": "LOOP_BLOCKED"}))
    resumed = resume_of(run.run_dir)
    rebase_on_step(run, resumed, "loop")
    with monkeypatch.context() as patch:
        patch.setattr("glide.routelog.apply_pending", crash)
        with pytest.raises(Crash):
            drive(run, run.pipe, stub_invoke(), resumed)

    run = capped_run(build, tmp_path, LOOP, 1)
    resumed = resume_of(run.run_dir)
    rebase_on_step(run, resumed, "loop")

    assert drive(run, run.pipe, stub_invoke(), resumed)["state"] == "rejected"
    assert ledger_of(run.run_dir)["steps"]["loop"]["visits"] == 3


@pytest.mark.parametrize("way", ["mark-done", "from-step"])
def test_the_cap_error_names_two_commands_that_continue_the_run(
    build: Any, tmp_path: Path, way: str
) -> None:
    """With no ``on_exhausted``, each command in the message finishes the run."""
    steps = {
        "b": {k: v for k, v in CHAIN["b"].items() if k != "on_exhausted"},
        "c": CHAIN["c"],
    }
    run = capped_run(build, tmp_path, steps, 1)
    drive(run, run.pipe, stub_invoke({"c": "C_BLOCKED"}))
    resumed = {**resume_of(run.run_dir), "current": "b"}
    with pytest.raises(Fail) as caught:
        drive(run, run.pipe, stub_invoke(), resumed)
    assert "--mark-done b SIGNAL --force" in str(caught.value)
    assert "--from-step b" in str(caught.value)

    run = capped_run(build, tmp_path, steps, 1)
    if way == "mark-done":
        assert mark_done(run, "b", "B_DONE", force=True)["advanced_to"] == "c"
        resumed = resume_of(run.run_dir)
    else:
        resumed = resume_of(run.run_dir)
        rebase_on_step(run, resumed, "b")
    run = capped_run(build, tmp_path, steps, 1)
    assert drive(run, run.pipe, stub_invoke(), resumed)["state"] == "completed"
