# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Operator recovery with `--mark-done` writes the outcome and the run log.

Source: `glide/runner_app.py` (`recover`), `glide/markdone.py`.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from builders import ledger_of, stub_invoke
from glide.cliparse import EXIT_OK, EXIT_TERMINAL
from glide.commit import read_pending
from glide.outcomerecord import RESULT_FILENAME
from glide.router import drive
from glide.runlog import latest_run_log
from glide.runner_app import execute, recover
from glide.runprep import guard_finished
from steps import edge_step, one_step
from test_authority import build_run


def _lookup(name: str) -> str:
    """Resolve every harness to a stub path."""
    return f"/stub/{name}"


def _blocked_run(
    build: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    steps: dict[str, Any],
    **kwargs: Any,
) -> Any:
    """Run the pipeline once, with step `s` ending as blocked."""
    run = build_run(build, steps, tmp_path, **kwargs)
    plan = run.plan
    assert plan is not None

    def unchanged_plan(*_: Any, **__: Any) -> tuple[dict[str, Any], bool]:
        return plan, False

    monkeypatch.setattr("glide.runner_app._lookup", lambda: _lookup)
    monkeypatch.setattr("glide.runner_app.plan_harnesses", unchanged_plan)
    monkeypatch.setattr("glide.invoke.invoke", stub_invoke({"s": "S_BLOCKED"}))
    args = SimpleNamespace(fresh=False, customize_harness=False, resume=False)
    assert execute(run, args) == 1
    return run


def _mark_done(run: Any) -> int:
    """Recover step `s` with the operator's completion signal."""
    return recover(run, SimpleNamespace(mark_done=("s", "S_DONE"), force=False))


def _mark_done_as(run: Any, step_id: str, signal: str) -> int:
    """Recover step `step_id` with the operator's signal."""
    return recover(run, SimpleNamespace(mark_done=(step_id, signal), force=False))


def _record(run: Any) -> dict[str, Any]:
    """Return the written `result.json`."""
    return json.loads((run.run_dir / RESULT_FILENAME).read_text())


def test_mark_done_rewrites_result_json_for_a_blocked_run(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A recovered run that completes is no longer recorded as blocked."""
    run = _blocked_run(build, tmp_path, monkeypatch, {"s": one_step()})
    assert _record(run)["state"] == "blocked"

    assert _mark_done(run) == EXIT_OK

    record = _record(run)
    assert record["state"] == "done"
    assert record["next"] == "completed"


@pytest.mark.parametrize(
    "signal",
    ["S_REJECTED", "S_HALT"],
)
def test_mark_done_into_a_non_completed_end_exits_terminal(
    build: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    signal: str,
) -> None:
    """A recovery that ends the run anywhere but completed exits 1, as a live run does."""
    steps = {"s": edge_step(S_REJECTED="rejected", S_HALT="blocked")}
    run = _blocked_run(
        build, tmp_path, monkeypatch, steps, ends=["completed", "rejected", "blocked"]
    )

    outcome = recover(run, SimpleNamespace(mark_done=("s", signal), force=False))

    assert outcome == EXIT_TERMINAL


def test_mark_done_that_advances_records_the_next_step(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A recovery that advances the run names the step it advanced to."""
    steps = {"s": edge_step(S_DONE="t"), "t": one_step()}
    run = _blocked_run(build, tmp_path, monkeypatch, steps)

    assert _mark_done(run) == EXIT_OK

    record = _record(run)
    assert record["state"] == "repair_pending"
    assert record["step"] == "s"
    assert record["next"] == "t"
    assert record["via"] == "mark-done"


def test_mark_done_appends_its_signal_after_a_blocked_line(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The operator's signal is the last line of the run log, after S_BLOCKED."""
    run = _blocked_run(build, tmp_path, monkeypatch, {"s": one_step()})
    log_path = latest_run_log(run.run_dir, "s")
    assert log_path is not None

    assert _mark_done(run) == EXIT_OK

    lines = [line for line in log_path.read_text().splitlines() if line.strip()]
    assert lines[-1] == "S_DONE"


def test_mark_done_that_advances_leaves_the_run_resumable(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An advancing recovery keeps resume.json at the target, so the next run continues."""
    steps = {"s": edge_step(S_DONE="t"), "t": one_step()}
    run = _blocked_run(build, tmp_path, monkeypatch, steps)

    assert _mark_done(run) == EXIT_OK

    marker = run.run_dir / "run.json"
    assert not marker.exists() or json.loads(marker.read_text())["state"] != "advanced"
    resume = json.loads((run.run_dir / "resume.json").read_text())
    assert resume["current"] == "t"
    guard_finished(run, False)


def test_mark_done_proves_the_ledger_against_a_pending_commit(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A crash after the ledger write leaves a stale snapshot; --mark-done still advances.

    The snapshot predates the step, so it has no output for it. The pending commit
    holds the output the run will hold, and the ledger is proven against that, as
    `load_resume` does (resumecheck.verify_resume).
    """
    from glide import commit

    steps = {"a": edge_step(A_DONE="b"), "b": one_step()}
    run = build_run(build, steps, tmp_path)
    run.persist_rotation = False
    real_write = commit.write_json_atomic

    def crash_before_resume(path: Path, data: Any, **options: Any) -> None:
        """Write everything except the resume snapshot, then crash."""
        if Path(path).name == "resume.json":
            raise RuntimeError("crash after the ledger write")
        real_write(path, data, **options)

    monkeypatch.setattr(commit, "write_json_atomic", crash_before_resume)
    with pytest.raises(RuntimeError, match="crash after the ledger write"):
        drive(run, run.pipe, stub_invoke())
    monkeypatch.undo()
    assert read_pending(run.run_dir) is not None
    assert "a" in ledger_of(run.run_dir)["steps"]

    resumed = build_run(build, steps, tmp_path)
    assert _mark_done_as(resumed, "a", "A_DONE") == EXIT_OK
    assert _record(resumed)["next"] == "b"
