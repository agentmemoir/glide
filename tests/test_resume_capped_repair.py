# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A crash in a step at its round cap leaves a run that the next resumes finish.

Sources: ``glide/repair.py`` (an automatic repair routes as the routing loop does)
and ``glide/recovery.py`` (a repair marker for a step the ledger already holds is
removed). Regression tests for glide issue #208.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from builders import ledger_of, resume_of, stub_invoke
from glide.commit import read_pending
from glide.errors import Fail
from glide.router import drive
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


def capped_run(build: Any, root: Path, steps: dict[str, Any], rounds: int) -> Any:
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


def crash(*_args: Any, **_kwargs: Any) -> Any:
    """Stop the process here."""
    raise Crash


def resumes(build: Any, root: Path, steps: dict[str, Any], rounds: int) -> Any:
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
        run = capped_run(build, root, steps, rounds)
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

    run = capped_run(build, root, LOOP, 2)
    real = routelog.apply_pending
    calls: list[int] = []

    def second_commit_crashes(*args: Any, **kwargs: Any) -> Any:
        """Apply the first round's commit, then stop at the second."""
        calls.append(1)
        return real(*args, **kwargs) if len(calls) == 1 else crash()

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

    states, ran = resumes(build, tmp_path, LOOP, 2)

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

    states, ran = resumes(build, tmp_path, LOOP, 2)

    assert (states, ran) == (["repair_pending", "rejected"], [])
    assert not (run_dir / "repair.json").exists()


def test_a_capped_step_with_no_on_exhausted_stops_with_the_loop_error(
    build: Any, tmp_path: Path
) -> None:
    """The resume gives the routing loop's own error and queues no repair."""
    steps = {"loop": {k: v for k, v in LOOP["loop"].items() if k != "on_exhausted"}}
    message = "step loop: loop cap hit with no on_exhausted"
    run = capped_run(build, tmp_path, steps, 2)
    with pytest.raises(Fail, match=message):
        drive(run, run.pipe, stub_invoke())

    with pytest.raises(Fail, match=message):
        resumes(build, tmp_path, steps, 2)
    assert not (run.run_dir / "repair.json").exists()


def _b_then_c(build: Any, root: Path) -> Any:
    """Return a run over `b` -> `c` with default settings and no ``on_exhausted``."""
    steps = {
        "b": {"record_as": "B", "bindings": {"X": "work"}, "when": {"B_DONE": "c"}},
        "c": {"record_as": "C", "bindings": {"X": "work"}, "end": "completed"},
    }
    return build_run(build, steps, root)


def _marker_left_for_recorded_b(
    build: Any, root: Path, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """Cut the repair of `b` after its journal, then let `c` fail.

    Returns:
        The run directory: `b` is in the ledger, the run is at `c`, and the
        repair marker still names `b`.
    """
    run = _b_then_c(build, root)
    with monkeypatch.context() as patch:
        patch.setattr("glide.router.commit", crash)
        with pytest.raises(Crash):
            drive(run, run.pipe, stub_invoke())
    run = _b_then_c(build, root)
    with monkeypatch.context() as patch:
        patch.setattr("glide.routelog.apply_pending", crash)
        with pytest.raises(Crash):
            drive(run, run.pipe, stub_invoke(), resume_of(run.run_dir))
    run = _b_then_c(build, root)
    with pytest.raises(Fail, match="missing expected signal"):
        never = stub_invoke(missing_signal_steps=["c"])
        drive(run, run.pipe, never, resume_of(run.run_dir))
    assert json.loads((run.run_dir / "repair.json").read_text())["step"] == "b"
    assert resume_of(run.run_dir)["current"] == "c"
    return Path(run.run_dir)


def test_a_marker_for_a_recorded_step_does_not_stop_later_resumes(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A repair cut after its journal leaves a marker; the run still finishes."""
    run_dir = _marker_left_for_recorded_b(build, tmp_path, monkeypatch)

    run = _b_then_c(build, tmp_path)
    outcome = drive(run, run.pipe, stub_invoke(), resume_of(run_dir))

    assert outcome["state"] == "completed"
    assert not (run_dir / "repair.json").exists()


def test_a_marker_with_another_task_hash_is_still_retried(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The ledger entry proves another attempt, so the marker's step is retried."""
    run_dir = _marker_left_for_recorded_b(build, tmp_path, monkeypatch)
    marker = json.loads((run_dir / "repair.json").read_text())
    marker["evidence"]["task_sha256"] = "0" * 64
    (run_dir / "repair.json").write_text(json.dumps(marker))
    ran: list[str] = []

    def invoke(*_args: Any, **kwargs: Any) -> Any:
        """Note a step that a harness would run for."""
        ran.append(str(kwargs.get("sid")))
        raise Crash

    run = _b_then_c(build, tmp_path)
    outcome = drive(run, run.pipe, invoke, resume_of(run_dir))

    assert (outcome["state"], ran) == ("repair_pending", [])
    assert resume_of(run_dir)["current"] == "b"
    assert json.loads((run_dir / "repair.json").read_text())["step"] == "b"
