# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Tests for the two-tick repair of a missing completion record.

Source: ``glide/recovery.py`` and ``glide/ledger.py``.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from builders import ledger_of, resume_of, stub_invoke
from glide import repair
from glide.errors import Fail
from glide.recovery import REPAIR_FILENAME, REPAIR_PENDING
from glide.router import drive
from steps import edge_step, one_step
from test_authority import build_run

# The per-invocation nonce the repair evidence must match.
NONCE = "abc123"


def _snapshot(current: str, **extra: Any) -> dict[str, Any]:
    """Build a minimal typed resume snapshot with no saved output."""
    snap: dict[str, Any] = {
        "current": current,
        "outputs": {},
        "visits": {current: 1},
        "harness_use": {current: 0},
        "prev_step": None,
        "transcript": [],
        "events": [],
        "task_file": f"{current}-task-r1.md",
        "task_sha256": hashlib.sha256(_task_text().encode()).hexdigest(),
    }
    snap.update(extra)
    return snap


def _task_text() -> str:
    """Return the task file a finished attempt leaves, byte for byte."""
    return (
        "Do the work.\n\n"
        f"## Signal nonce for this invocation: `{NONCE}`\n\n"
        "Append this nonce as a separate token after your signal word.\n"
    )


def _finished(run: Any, step_id: str, signal: str) -> None:
    """Write the task snapshot and run log a finished, unsignalled attempt leaves.

    The signal carries the task's nonce, which is what the repair evidence must
    match to prove the current attempt finished.
    """
    task = _task_text()
    (run.run_dir / f"{step_id}-task-r1.md").write_text(task)
    (run.run_dir / f"{step_id}-task-r1.log").write_text(f"work\n{signal} {NONCE}\n")


def _forbid_harness(*_: Any, **__: Any) -> tuple[str, dict[str, Any]]:
    """Fail the test if any harness is launched."""
    raise AssertionError("the repair tick must not launch a harness")


class TestTwoTickRepair:
    """A step with evidence is repaired on one tick and proven on the next."""

    def test_repair_tick_writes_output_and_ledger_without_a_harness(
        self, build: Any, tmp_path: Path
    ) -> None:
        """The first tick writes the output and ledger, then pauses."""
        run = build_run(build, {"s": one_step()}, tmp_path)
        _finished(run, "s", "S_DONE")
        snapshot = _snapshot("s")
        (run.run_dir / "resume.json").write_text(json.dumps(snapshot))

        outcome = drive(run, run.pipe, _forbid_harness, resumed=snapshot)

        assert outcome["state"] == REPAIR_PENDING
        resumed = resume_of(run.run_dir)
        assert resumed["current"] == "s"
        assert resumed["outputs"]["s"] == f"work\nS_DONE {NONCE}\n"
        entry = ledger_of(run.run_dir)["steps"]["s"]
        assert entry["via"] == "auto-repair"
        assert entry["repaired_at"]
        assert not (run.run_dir / REPAIR_FILENAME).exists()

    def test_next_tick_proves_the_repair_and_advances(
        self, build: Any, tmp_path: Path
    ) -> None:
        """The next tick re-proves the entry and starts the routed step."""
        steps = {
            "developer": edge_step(DEVELOPER_DONE="adversary"),
            "adversary": one_step(),
        }
        run = build_run(build, steps, tmp_path)
        _finished(run, "developer", "DEVELOPER_DONE")
        snapshot = _snapshot("developer")
        (run.run_dir / "resume.json").write_text(json.dumps(snapshot))

        first = drive(run, run.pipe, _forbid_harness, resumed=snapshot)
        assert first["state"] == REPAIR_PENDING

        invoked: list[str] = []

        def invoke(
            harness: str,
            task_path: Path,
            log_path: Path,
            *,
            sid: str | None = None,
            nonce: str | None = None,
            **_: Any,
        ) -> tuple[str, dict[str, Any]]:
            invoked.append(str(sid))
            log_path.write_text(f"done\nADVERSARY_DONE {nonce}\n")
            return log_path.read_text(), {}

        second = drive(run, run.pipe, invoke, resumed=resume_of(run.run_dir))
        assert second["state"] == "completed"
        assert invoked == ["adversary"]
        assert ledger_of(run.run_dir)["steps"]["developer"]["via"] == "auto-repair"

    def test_a_crash_before_clearing_the_repair_record_still_advances(
        self, build: Any, tmp_path: Path
    ) -> None:
        """A pending record left after the ledger write is cleaned on the next tick."""
        run = build_run(build, {"s": one_step()}, tmp_path)
        _finished(run, "s", "S_DONE")
        snapshot = _snapshot("s")
        (run.run_dir / "resume.json").write_text(json.dumps(snapshot))
        first = drive(run, run.pipe, _forbid_harness, resumed=snapshot)
        assert first["state"] == REPAIR_PENDING
        (run.run_dir / REPAIR_FILENAME).write_text(
            json.dumps({"status": "pending", "step": "s"})
        )

        second = drive(run, run.pipe, _forbid_harness, resumed=resume_of(run.run_dir))
        assert second["state"] == "completed"
        assert not (run.run_dir / REPAIR_FILENAME).exists()

    def test_a_lost_saved_output_stops_as_own_state_damage(
        self, build: Any, tmp_path: Path
    ) -> None:
        """A stored entry whose output vanished is damage, not a repair case."""
        run = build_run(build, {"s": one_step()}, tmp_path)
        _finished(run, "s", "S_DONE")
        snapshot = _snapshot("s")
        (run.run_dir / "resume.json").write_text(json.dumps(snapshot))
        assert drive(run, run.pipe, _forbid_harness, resumed=snapshot)["state"] == (
            REPAIR_PENDING
        )
        without_output = dict(resume_of(run.run_dir), outputs={})
        (run.run_dir / "resume.json").write_text(json.dumps(without_output))

        with pytest.raises(Fail, match="output is gone"):
            drive(run, run.pipe, _forbid_harness, resumed=without_output)

    def test_a_lost_ledger_entry_repairs_again_instead_of_advancing(
        self, build: Any, tmp_path: Path
    ) -> None:
        """A saved output without its entry is repaired from evidence again."""
        run = build_run(build, {"s": one_step()}, tmp_path)
        _finished(run, "s", "S_DONE")
        snapshot = _snapshot("s")
        (run.run_dir / "resume.json").write_text(json.dumps(snapshot))
        assert drive(run, run.pipe, _forbid_harness, resumed=snapshot)["state"] == (
            REPAIR_PENDING
        )
        with_output = resume_of(run.run_dir)
        (run.run_dir / "ledger.json").unlink()

        second = drive(run, run.pipe, _forbid_harness, resumed=with_output)
        assert second["state"] == REPAIR_PENDING
        assert ledger_of(run.run_dir)["steps"]["s"]["via"] == "auto-repair"

    def test_a_corrupt_repair_record_is_handled(
        self, build: Any, tmp_path: Path
    ) -> None:
        """An unreadable marker must not stop the tick that would replace it."""
        run = build_run(build, {"s": one_step()}, tmp_path)
        _finished(run, "s", "S_DONE")
        snapshot = _snapshot("s")
        (run.run_dir / "resume.json").write_text(json.dumps(snapshot))
        (run.run_dir / REPAIR_FILENAME).write_text("{not json")

        outcome = drive(run, run.pipe, _forbid_harness, resumed=snapshot)
        assert outcome["state"] == REPAIR_PENDING
        assert not (run.run_dir / REPAIR_FILENAME).exists()

    def test_a_moved_git_commit_never_stops_the_tick(
        self, build: Any, tmp_path: Path, monkeypatch: Any
    ) -> None:
        """The recorded commit is advisory: the tick routes on the entry alone."""
        steps = {
            "developer": edge_step(DEVELOPER_DONE="adversary"),
            "adversary": one_step(),
        }
        run = build_run(build, steps, tmp_path)
        _finished(run, "developer", "DEVELOPER_DONE")
        snapshot = _snapshot("developer")
        (run.run_dir / "resume.json").write_text(json.dumps(snapshot))
        assert drive(run, run.pipe, _forbid_harness, resumed=snapshot)["state"] == (
            REPAIR_PENDING
        )
        ledger = ledger_of(run.run_dir)
        ledger["steps"]["developer"]["git_head"] = "a" * 40
        (run.run_dir / "ledger.json").write_text(json.dumps(ledger))

        def moved(repo: Path) -> str:
            return "b" * 40

        monkeypatch.setattr("glide.ledger.git_head", moved)

        def invoke(
            harness: str,
            task_path: Path,
            log_path: Path,
            *,
            nonce: str | None = None,
            **_: Any,
        ) -> tuple[str, dict[str, Any]]:
            log_path.write_text(f"done\nADVERSARY_DONE {nonce}\n")
            return log_path.read_text(), {}

        second = drive(run, run.pipe, invoke, resumed=resume_of(run.run_dir))
        assert second["state"] == "completed"

    def test_a_failed_proof_keeps_the_resume_on_the_repaired_step(
        self, build: Any, tmp_path: Path
    ) -> None:
        """A changed artifact raises before the resume moves to the next step."""
        steps = {
            "a": {
                "record_as": "S",
                "bindings": {"X": "work"},
                "when": {"A_DONE": "b"},
                "require_file": "out.json",
            },
            "b": one_step(),
        }
        run = build_run(build, steps, tmp_path)
        _finished(run, "a", "A_DONE")
        artifact = run.run_dir / "out.json"
        artifact.write_text('{"a": 1}')
        snapshot = _snapshot("a")
        (run.run_dir / "resume.json").write_text(json.dumps(snapshot))
        assert drive(run, run.pipe, _forbid_harness, resumed=snapshot)["state"] == (
            REPAIR_PENDING
        )
        artifact.write_text('{"a": 2}')

        with pytest.raises(Fail, match="artifact out.json changed"):
            drive(run, run.pipe, _forbid_harness, resumed=resume_of(run.run_dir))
        assert resume_of(run.run_dir)["current"] == "a"


class TestFailedRepair:
    """A failed repair leaves a record, retries, and never halts."""

    def test_failure_leaves_repair_json_and_retries(
        self, build: Any, tmp_path: Path, monkeypatch: Any
    ) -> None:
        """The tick reports repair_pending while the record explains the failure."""
        steps = {
            "developer": edge_step(DEVELOPER_DONE="adversary"),
            "adversary": one_step(),
        }
        run = build_run(build, steps, tmp_path)
        _finished(run, "developer", "DEVELOPER_DONE")
        snapshot = _snapshot("developer")
        (run.run_dir / "resume.json").write_text(json.dumps(snapshot))

        real_mark_done = repair.mark_done
        attempts = 0

        def flaky(*args: Any, **kwargs: Any) -> dict[str, Any]:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise Fail("transient repair failure")
            return real_mark_done(*args, **kwargs)

        monkeypatch.setattr(repair, "mark_done", flaky)

        first = drive(run, run.pipe, _forbid_harness, resumed=snapshot)
        assert first["state"] == REPAIR_PENDING
        record = json.loads((run.run_dir / REPAIR_FILENAME).read_text())
        assert record["status"] == "failed"
        assert "transient repair failure" in record["error"]
        assert resume_of(run.run_dir)["current"] == "developer"
        assert not (run.run_dir / "ledger.json").exists()

        second = drive(run, run.pipe, _forbid_harness, resumed=resume_of(run.run_dir))
        assert second["state"] == REPAIR_PENDING
        assert attempts == 2
        assert not (run.run_dir / REPAIR_FILENAME).exists()
        assert ledger_of(run.run_dir)["steps"]["developer"]["via"] == "auto-repair"


class TestNoEvidence:
    """Without evidence the existing re-run behaviour stays."""

    def test_no_log_still_reruns_the_step(self, build: Any, tmp_path: Path) -> None:
        """An empty run directory is not proof that the step finished."""
        run = build_run(build, {"s": one_step()}, tmp_path)
        snapshot = _snapshot("s")
        (run.run_dir / "resume.json").write_text(json.dumps(snapshot))
        invoked = stub_invoke()
        seen: list[str] = []

        def invoke(*args: Any, **kwargs: Any) -> tuple[str, dict[str, Any]]:
            seen.append(str(kwargs.get("sid")))
            return invoked(*args, **kwargs)

        outcome = drive(run, run.pipe, invoke, resumed=snapshot)
        assert outcome["state"] == "completed"
        assert seen == ["s"]
        assert not (run.run_dir / REPAIR_FILENAME).exists()


def test_a_blocked_signal_is_not_repair_evidence(build: Any, tmp_path: Path) -> None:
    """A blocked step did not finish, so the repair must not advance it."""
    run = build_run(build, {"s": one_step()}, tmp_path)
    _finished(run, "s", "S_BLOCKED because")
    snapshot = _snapshot("s")
    (run.run_dir / "resume.json").write_text(json.dumps(snapshot))

    seen: list[str] = []

    def invoke(
        harness: str,
        task_path: Path,
        log_path: Path,
        *,
        sid: str | None = None,
        **_: Any,
    ) -> tuple[str, dict[str, Any]]:
        seen.append(str(sid))
        return "nothing", {}

    with pytest.raises(Fail, match="missing expected signal"):
        drive(run, run.pipe, invoke, resumed=snapshot)
    assert seen == ["s"]
