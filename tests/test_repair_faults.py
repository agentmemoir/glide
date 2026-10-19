# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Fault-injection tests for the two-tick repair protocol.

Failures are injected at the file-operation boundary: a stubbed write raises
``Fail`` exactly where a full disk or a read-only run directory would. Nothing
sleeps, and no timer decides an outcome.

Source: ``glide/recovery.py``, ``glide/commit.py``, ``glide/ledger.py``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from builders import ledger_of, resume_of
from glide import commit as commit_module
from glide import recovery
from glide.errors import Fail
from glide.recovery import REPAIR_FILENAME, REPAIR_PENDING
from glide.router import drive
from steps import one_step
from test_authority import build_run
from test_repair import _finished, _forbid_harness, _snapshot


def test_a_journal_write_fault_records_failed_and_retries(
    build: Any, tmp_path: Path, monkeypatch: Any
) -> None:
    """A failed journal write leaves a failed record; the next tick retries."""
    run = build_run(build, {"s": one_step()}, tmp_path)
    _finished(run, "s", "S_DONE")
    snapshot = _snapshot("s")
    (run.run_dir / "resume.json").write_text(json.dumps(snapshot))

    real_commit_write = commit_module.write_json_atomic
    failed = False

    def flaky_write(path: Path, value: object) -> None:
        nonlocal failed
        if not failed:
            failed = True
            raise Fail("injected: cannot write the pending commit")
        real_commit_write(path, value)

    monkeypatch.setattr(commit_module, "write_json_atomic", flaky_write)

    first = drive(run, run.pipe, _forbid_harness, resumed=snapshot)
    assert first["state"] == REPAIR_PENDING
    record = json.loads((run.run_dir / REPAIR_FILENAME).read_text())
    assert record["status"] == "failed"
    assert "injected" in record["error"]
    assert not (run.run_dir / "ledger.json").exists()

    second = drive(run, run.pipe, _forbid_harness, resumed=resume_of(run.run_dir))
    assert second["state"] == REPAIR_PENDING
    assert ledger_of(run.run_dir)["steps"]["s"]["via"] == "auto-repair"
    assert not (run.run_dir / REPAIR_FILENAME).exists()


def test_repeated_failure_keeps_the_failed_record(
    build: Any, tmp_path: Path, monkeypatch: Any
) -> None:
    """Two failed ticks keep the record and still report repair_pending."""
    run = build_run(build, {"s": one_step()}, tmp_path)
    _finished(run, "s", "S_DONE")
    snapshot = _snapshot("s")
    (run.run_dir / "resume.json").write_text(json.dumps(snapshot))

    def always_fail(*args: Any, **kwargs: Any) -> dict[str, Any]:
        raise Fail("injected: repair cannot complete")

    monkeypatch.setattr(recovery, "mark_done", always_fail)

    for _ in range(2):
        assert drive(run, run.pipe, _forbid_harness, resumed=snapshot)["state"] == (
            REPAIR_PENDING
        )
        record = json.loads((run.run_dir / REPAIR_FILENAME).read_text())
        assert record["status"] == "failed"
        assert "repair cannot complete" in record["error"]
    assert resume_of(run.run_dir)["current"] == "s"
    assert not (run.run_dir / "ledger.json").exists()


def test_a_pending_record_without_a_ledger_is_retried(
    build: Any, tmp_path: Path
) -> None:
    """A crash before the ledger write leaves pending, which the next tick retries."""
    run = build_run(build, {"s": one_step()}, tmp_path)
    _finished(run, "s", "S_DONE")
    snapshot = _snapshot("s")
    (run.run_dir / "resume.json").write_text(json.dumps(snapshot))
    (run.run_dir / REPAIR_FILENAME).write_text(
        json.dumps({"status": "pending", "step": "s"})
    )

    outcome = drive(run, run.pipe, _forbid_harness, resumed=snapshot)
    assert outcome["state"] == REPAIR_PENDING
    assert ledger_of(run.run_dir)["steps"]["s"]["via"] == "auto-repair"
    assert not (run.run_dir / REPAIR_FILENAME).exists()


def test_a_marker_write_fault_does_not_strand_the_run(
    build: Any, tmp_path: Path, monkeypatch: Any
) -> None:
    """A failed success-marker write still leaves the entry that proves the step."""
    run = build_run(build, {"s": one_step()}, tmp_path)
    _finished(run, "s", "S_DONE")
    snapshot = _snapshot("s")
    (run.run_dir / "resume.json").write_text(json.dumps(snapshot))

    real_write = recovery.write_json_atomic
    calls = 0

    def flaky_write(path: Path, value: object) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise Fail("injected: cannot write the ok marker")
        real_write(path, value)

    monkeypatch.setattr(recovery, "write_json_atomic", flaky_write)

    first = drive(run, run.pipe, _forbid_harness, resumed=snapshot)
    assert first["state"] == REPAIR_PENDING
    assert ledger_of(run.run_dir)["steps"]["s"]["via"] == "auto-repair"
    record = json.loads((run.run_dir / REPAIR_FILENAME).read_text())
    assert record["status"] == "failed"

    second = drive(run, run.pipe, _forbid_harness, resumed=resume_of(run.run_dir))
    assert second["state"] == "completed"
    assert not (run.run_dir / REPAIR_FILENAME).exists()


def test_a_first_tick_does_not_advance_before_the_output_and_entry_exist(
    build: Any, tmp_path: Path
) -> None:
    """The repaired step stays current on its tick, with both proofs written."""
    run = build_run(build, {"s": one_step()}, tmp_path)
    _finished(run, "s", "S_DONE")
    snapshot = _snapshot("s")
    (run.run_dir / "resume.json").write_text(json.dumps(snapshot))

    outcome = drive(run, run.pipe, _forbid_harness, resumed=snapshot)
    assert outcome["state"] == REPAIR_PENDING
    assert resume_of(run.run_dir)["current"] == "s"
    assert resume_of(run.run_dir)["outputs"]["s"] == "work\nS_DONE\n"
    assert ledger_of(run.run_dir)["steps"]["s"]["output_sha256"]
