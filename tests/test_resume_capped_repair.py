# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A crash in a step at its round cap leaves a run that the next resumes finish.

Sources: ``glide/repair.py`` (an automatic repair routes as the routing loop does)
and ``glide/recovery.py`` (the ``--from-step`` rerun visit is restored before the
crash journal is checked). Regression tests for glide issue #208.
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
from test_authority import build_run

# `loop` routes to itself and is capped at two rounds.
LOOP = {
    "loop": {
        "record_as": "L",
        "bindings": {"X": "work"},
        "on_exhausted": "rejected",
        "when": {"LOOP_DONE": "loop"},
    }
}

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


def _run(build: Any, root: Path, steps: dict[str, Any], rounds: int) -> Any:
    """Return a run over ``steps`` with a pipeline-wide round cap."""
    return build_run(
        build,
        steps,
        root,
        ends=["completed", "rejected"],
        extra=f"default_rounds: {rounds}\n",
    )


class Crash(RuntimeError):
    """The process ended at the simulated boundary."""


def _crash(*_args: Any, **_kwargs: Any) -> Any:
    """Stop the process here."""
    raise Crash


def _resumes(build: Any, root: Path, steps: dict[str, Any], rounds: int) -> Any:
    """Resume until the run leaves ``repair_pending``, three ticks at most.

    Returns:
        The state of each tick, and the steps a harness ran for.
    """
    states: list[str] = []
    ran: list[str] = []
    stub = stub_invoke()

    def invoke(*args: Any, **kwargs: Any) -> Any:
        """Note the step, then answer as the stub does."""
        ran.append(str(kwargs.get("sid")))
        return stub(*args, **kwargs)

    for _tick in range(3):
        run = _run(build, root, steps, rounds)
        outcome = drive(run, run.pipe, invoke, resume_of(run.run_dir))
        states.append(str(outcome["state"]))
        if states[-1] != "repair_pending":
            break
    return states, ran


def _loop_crashed_at_its_cap(
    build: Any, root: Path, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """Stop `loop` after the journal of its capped second round is written.

    Returns:
        The run directory.
    """
    from glide import routelog

    run = _run(build, root, LOOP, 2)
    real = routelog.apply_pending
    calls: list[int] = []

    def second_commit_crashes(*args: Any, **kwargs: Any) -> Any:
        """Apply the first round's commit, then stop at the second."""
        calls.append(1)
        return real(*args, **kwargs) if len(calls) == 1 else _crash()

    with monkeypatch.context() as patch:
        patch.setattr(routelog, "apply_pending", second_commit_crashes)
        with pytest.raises(Crash):
            drive(run, run.pipe, stub_invoke())
    assert read_pending(run.run_dir) is not None
    return Path(run.run_dir)


def test_a_capped_step_with_a_changed_log_ends_at_on_exhausted(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Trigger 1: the journal no longer matches the log, so the repair ends the run."""
    run_dir = _loop_crashed_at_its_cap(build, tmp_path, monkeypatch)
    with (run_dir / "loop-task-r2.log").open("a") as log:
        log.write("one more line\n")

    states, ran = _resumes(build, tmp_path, LOOP, 2)

    assert states[-1] == "rejected"
    assert states.count("repair_pending") <= 1
    assert ran == []
    assert ledger_of(run_dir)["steps"]["loop"]["routed_to"] == "rejected"


def test_a_failed_marker_from_an_earlier_tick_is_repaired(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A run left with a dropped journal and a failed marker finishes too."""
    run_dir = _loop_crashed_at_its_cap(build, tmp_path, monkeypatch)
    (run_dir / ".pending-commit.json").unlink()
    marker = {"status": "failed", "step": "loop", "error": "step is at max_rounds"}
    (run_dir / "repair.json").write_text(json.dumps(marker))

    states, ran = _resumes(build, tmp_path, LOOP, 2)

    assert (states, ran) == (["repair_pending", "rejected"], [])
    assert not (run_dir / "repair.json").exists()


def test_a_capped_step_with_no_on_exhausted_stops_with_the_loop_error(
    build: Any, tmp_path: Path
) -> None:
    """The resume gives the routing loop's own error and queues no repair."""
    steps = {"loop": {k: v for k, v in LOOP["loop"].items() if k != "on_exhausted"}}
    message = "step loop: loop cap hit with no on_exhausted"
    run = _run(build, tmp_path, steps, 2)
    with pytest.raises(Fail, match=message):
        drive(run, run.pipe, stub_invoke())

    with pytest.raises(Fail, match=message):
        _resumes(build, tmp_path, steps, 2)
    assert not (run.run_dir / "repair.json").exists()


def _rerun_b_until(
    build: Any, root: Path, monkeypatch: pytest.MonkeyPatch, target: str
) -> Path:
    """Rerun `b` at its cap with ``--from-step`` and stop at ``target``.

    Returns:
        The run directory.
    """
    run = _run(build, root, CHAIN, 1)
    blocked = drive(run, run.pipe, stub_invoke({"c": "C_BLOCKED"}))
    assert blocked["state"] == "blocked"
    resumed = resume_of(run.run_dir)
    rebase_on_step(run, resumed, "b")
    invoke = _crash if target == "invoke" else stub_invoke()
    with monkeypatch.context() as patch:
        if target != "invoke":
            patch.setattr(target, _crash)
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

    states, ran = _resumes(build, tmp_path, CHAIN, 1)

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

    states, ran = _resumes(build, tmp_path, CHAIN, 1)

    assert (states, ran) == (["rejected"], ["b"])


def test_a_resume_state_without_the_rerun_mark_still_loads(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without the mark the visit has no exemption, and the run still finishes."""
    run_dir = _rerun_b_until(build, tmp_path, monkeypatch, "glide.router.commit")
    saved = resume_of(run_dir)
    del saved["rerun_visit"]
    (run_dir / "resume.json").write_text(json.dumps(saved))

    states, ran = _resumes(build, tmp_path, CHAIN, 1)

    assert (states, ran) == (["repair_pending", "rejected"], [])


def test_mark_done_without_force_still_refuses_at_the_cap(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The operator command keeps its refusal; only ``--force`` passes the cap."""
    run_dir = _rerun_b_until(build, tmp_path, monkeypatch, "glide.router.commit")
    run = _run(build, tmp_path, CHAIN, 1)
    signal = (run_dir / "b-task-r2.log").read_text().splitlines()[-1]

    with pytest.raises(Fail, match=r"is at max_rounds \(1\)"):
        mark_done(run, "b", signal)
    assert ledger_of(run_dir)["steps"]["b"]["visits"] == 1


def test_a_rerun_named_by_the_resume_file_is_not_taken(
    build: Any, tmp_path: Path
) -> None:
    """Only ``--from-step`` names a rerun; the key in the file is dropped on load."""
    run = _run(build, tmp_path, CHAIN, 1)
    assert drive(run, run.pipe, stub_invoke({"c": "C_BLOCKED"}))["state"] == "blocked"
    saved = {**resume_of(run.run_dir), "rerun": "c"}
    (run.run_dir / "resume.json").write_text(json.dumps(saved))

    plain = load_resume(run, SimpleNamespace(resume=True, from_step=None, fresh=False))
    named = load_resume(run, SimpleNamespace(resume=True, from_step="b", fresh=False))

    assert plain is not None and "rerun" not in plain
    assert named is not None and named["rerun"] == "b"
