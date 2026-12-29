# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A command refused on a resumable run leaves its result.json as it was.

Source: glide/outcomerecord.py (write_failed_outcome), reached from glide/runner_app.py
(execute) when --mark-done or --repin-head is refused, and from its live path when the
engine fails after a resumed run has started. Regression tests for glide issue #259.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from builders import resume_of
from glide.cliparse import EXIT_CONFIG, EXIT_OK
from glide.errors import Fail
from glide.outcomerecord import RESULT_FILENAME
from glide.runner_app import execute
from steps import edge_step, one_step
from test_markdone_record import _blocked_run, _mark_done

MARK_DONE_UNKNOWN = SimpleNamespace(mark_done=("nope", "S_DONE"), force=False)
#: Refused: the blocked run has no ledger.json yet.
REPIN_HEAD = SimpleNamespace(repin_head=True, repin_reason="")
#: Step s blocks, so its target t has a predecessor with no completion record.
STEPS = {"s": edge_step(S_DONE="t"), "t": one_step()}


def _record(run: Any) -> str:
    """Return the text of result.json."""
    return (run.run_dir / RESULT_FILENAME).read_text()


def _rerun() -> SimpleNamespace:
    """The arguments of a plain rerun of a blocked run."""
    return SimpleNamespace(fresh=False, customize_harness=False, resume=False)


@pytest.mark.parametrize(
    ("args", "reason"),
    [
        (MARK_DONE_UNKNOWN, "resolves to no step"),
        (REPIN_HEAD, "no ledger.json in the run directory"),
    ],
    ids=["mark-done", "repin-head"],
)
def test_a_refused_command_leaves_a_blocked_record_as_it_was(
    build: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    args: SimpleNamespace,
    reason: str,
) -> None:
    """The command is refused, and result.json still says blocked."""
    run = _blocked_run(build, tmp_path, monkeypatch, {"s": one_step()})
    before = _record(run)
    assert json.loads(before)["state"] == "blocked"
    capsys.readouterr()  # drop the blocked run's own payload

    assert execute(run, args) == EXIT_CONFIG

    assert reason in capsys.readouterr().out
    assert _record(run) == before


def test_a_mark_done_refused_for_a_predecessor_keeps_the_blocked_record(
    build: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The predecessor check added in PR 277 leaves result.json as it was."""
    run = _blocked_run(build, tmp_path, monkeypatch, STEPS)
    before = _record(run)
    state = {**resume_of(run.run_dir), "current": "t"}
    (run.run_dir / "resume.json").write_text(json.dumps(state))
    (run.run_dir / "t-task-r1.log").write_text("work\n")
    capsys.readouterr()  # drop the blocked run's own payload

    args = SimpleNamespace(mark_done=("t", "T_DONE"), force=False)
    assert execute(run, args) == EXIT_CONFIG

    assert "unproven predecessors ['s']" in capsys.readouterr().out
    assert _record(run) == before


def test_a_refused_mark_done_keeps_a_repair_pending_record(
    build: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A recovery that advances the run records repair_pending; a refusal keeps it."""
    run = _blocked_run(build, tmp_path, monkeypatch, STEPS)
    assert _mark_done(run) == EXIT_OK
    before = _record(run)
    assert json.loads(before)["state"] == "repair_pending"
    capsys.readouterr()  # drop the advancing run's own payload

    assert execute(run, MARK_DONE_UNKNOWN) == EXIT_CONFIG

    assert _record(run) == before


def test_an_engine_failure_on_a_resumed_blocked_run_records_failed(
    build: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Once the engine starts the resumed step and fails, result.json says failed."""
    run = _blocked_run(build, tmp_path, monkeypatch, {"s": one_step()})
    capsys.readouterr()  # drop the blocked run's own payload

    def engine_fails(*_: Any, **__: Any) -> Any:
        raise Fail("engine: harness missing for step s")

    monkeypatch.setattr("glide.runner_app.drive", engine_fails)

    assert execute(run, _rerun()) == EXIT_CONFIG

    record = json.loads(_record(run))
    assert record["state"] == "failed"
    assert "harness missing for step s" in record["reason"]
