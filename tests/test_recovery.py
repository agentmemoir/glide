# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Tests for crash recovery, input hash verification, and resume safety.

Source: ``glide/recovery.py``, ``glide/router.py``, and ``glide/routelog.py``.
Issue: #62.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from builders import resume_of, stub_invoke
from glide.commit import KIND_ADVANCE, write_pending
from glide.jsonio import sha_file
from glide.router import drive
from steps import one_step
from test_authority import build_run


class TestPreInvocationResumeRecord:
    """Pre-invocation resume state records the task file and its hash."""

    def test_resume_records_task_file_and_sha256(
        self, build: Any, tmp_path: Path
    ) -> None:
        """The snapshot written before invoke carries task_file and task_sha256."""
        run = build_run(build, {"s": one_step()}, tmp_path)
        recorded_snapshot: dict[str, Any] = {}

        def invoke(
            harness: str,
            task_path: Path,
            log_path: Path,
            *,
            nonce: str | None = None,
            **kwargs: Any,
        ) -> tuple[str, dict[str, Any]]:
            snapshot = resume_of(run.run_dir)
            recorded_snapshot.update(snapshot)
            log_path.write_text(f"done\nS_DONE {nonce}\n")
            return f"done\nS_DONE {nonce}\n", {}

        outcome = drive(run, run.pipe, invoke)
        assert outcome["state"] == "completed"
        assert recorded_snapshot["current"] == "s"
        assert recorded_snapshot["task_file"] == "s-task-r1.md"
        task_on_disk = run.run_dir / "s-task-r1.md"
        assert recorded_snapshot["task_sha256"] == sha_file(task_on_disk)


class TestResumeMatchingTaskHash:
    """Resuming with a matching task hash continues at the recorded step."""

    def test_matching_task_hash_continues_at_recorded_step(
        self, build: Any, tmp_path: Path
    ) -> None:
        """A matching hash proves the input is unchanged; continues with resume file."""
        run = build_run(build, {"s": one_step(require_file="artifact.txt")}, tmp_path)
        task_file = run.run_dir / "s-task-r1.md"
        task_file.write_text("Original task instructions\n")
        partial_artifact = run.run_dir / "artifact.txt"
        partial_artifact.write_text("partial output from earlier attempt\n")

        snapshot: dict[str, Any] = {
            "current": "s",
            "task_file": "s-task-r1.md",
            "task_sha256": sha_file(task_file),
            "outputs": {},
            "visits": {"s": 1},
            "harness_use": {"s": 0},
            "prev_step": None,
            "transcript": [],
            "events": [],
        }
        (run.run_dir / "resume.json").write_text(json.dumps(snapshot))

        invoked_paths: list[Path] = []

        def invoke(
            harness: str,
            task_path: Path,
            log_path: Path,
            *,
            nonce: str | None = None,
            **kwargs: Any,
        ) -> tuple[str, dict[str, Any]]:
            invoked_paths.append(task_path)
            log_path.write_text(f"done\nS_DONE {nonce}\n")
            return f"done\nS_DONE {nonce}\n", {}

        outcome = drive(run, run.pipe, invoke, resumed=snapshot)
        assert outcome["state"] == "completed"
        assert len(invoked_paths) == 1
        assert invoked_paths[0].name == "s-resume-r2.md"
        assert outcome["events"][0]["resume_file"] == str(
            run.run_dir / "s-resume-r2.md"
        )
        assert partial_artifact.is_file()
        assert partial_artifact.read_text() == "partial output from earlier attempt\n"


class TestResumeChangedTaskHash:
    """Resuming with a mismatched task hash re-runs the step from scratch."""

    def test_changed_task_file_reruns_step_from_scratch(
        self, build: Any, tmp_path: Path
    ) -> None:
        """A changed task file clears partial artifacts and runs without resume frame."""
        run = build_run(build, {"s": one_step(require_file="artifact.txt")}, tmp_path)
        task_file = run.run_dir / "s-task-r1.md"
        task_file.write_text("Original task instructions\n")
        recorded_sha = sha_file(task_file)

        # Tamper with or modify the task file on disk so the hash mismatches
        task_file.write_text("Modified task instructions\n")
        partial_artifact = run.run_dir / "artifact.txt"
        partial_artifact.write_text("stale partial output from old input\n")

        snapshot: dict[str, Any] = {
            "current": "s",
            "task_file": "s-task-r1.md",
            "task_sha256": recorded_sha,
            "outputs": {},
            "visits": {"s": 1},
            "harness_use": {"s": 0},
            "prev_step": None,
            "transcript": [],
            "events": [],
        }
        (run.run_dir / "resume.json").write_text(json.dumps(snapshot))

        invoked_paths: list[Path] = []
        artifact_existed_at_invoke = False

        def invoke(
            harness: str,
            task_path: Path,
            log_path: Path,
            *,
            nonce: str | None = None,
            **kwargs: Any,
        ) -> tuple[str, dict[str, Any]]:
            nonlocal artifact_existed_at_invoke
            invoked_paths.append(task_path)
            artifact_existed_at_invoke = partial_artifact.is_file()
            # Produce fresh artifact as the step requires
            partial_artifact.write_text("fresh output\n")
            log_path.write_text(f"done\nS_DONE {nonce}\n")
            return f"done\nS_DONE {nonce}\n", {}

        outcome = drive(run, run.pipe, invoke, resumed=snapshot)
        assert outcome["state"] == "completed"
        assert len(invoked_paths) == 1
        assert invoked_paths[0].name == "s-task-r2.md"
        assert "resume_file" not in outcome["events"][0]
        assert not artifact_existed_at_invoke

    def test_missing_task_file_reruns_step_from_scratch(
        self, build: Any, tmp_path: Path
    ) -> None:
        """A missing task file is treated as a mismatch and re-runs cleanly."""
        run = build_run(build, {"s": one_step(require_file="artifact.txt")}, tmp_path)
        partial_artifact = run.run_dir / "artifact.txt"
        partial_artifact.write_text("stale output\n")

        snapshot: dict[str, Any] = {
            "current": "s",
            "task_file": "s-task-r1.md",
            "task_sha256": "0" * 64,
            "outputs": {},
            "visits": {"s": 1},
            "harness_use": {"s": 0},
            "prev_step": None,
            "transcript": [],
            "events": [],
        }
        (run.run_dir / "resume.json").write_text(json.dumps(snapshot))

        invoked_paths: list[Path] = []

        def invoke(
            harness: str,
            task_path: Path,
            log_path: Path,
            *,
            nonce: str | None = None,
            **kwargs: Any,
        ) -> tuple[str, dict[str, Any]]:
            invoked_paths.append(task_path)
            partial_artifact.write_text("fresh output\n")
            log_path.write_text(f"done\nS_DONE {nonce}\n")
            return f"done\nS_DONE {nonce}\n", {}

        outcome = drive(run, run.pipe, invoke, resumed=snapshot)
        assert outcome["state"] == "completed"
        assert len(invoked_paths) == 1
        assert invoked_paths[0].name == "s-task-r2.md"
        assert "resume_file" not in outcome["events"][0]


class TestRecoveryBackwardCompatibility:
    """Legacy resume files and commit orders behave predictably."""

    def test_legacy_resume_without_task_sha_proceeds_normally(
        self, build: Any, tmp_path: Path
    ) -> None:
        """A legacy resume file missing task_sha256 is handled gracefully."""
        run = build_run(build, {"s": one_step()}, tmp_path)
        snapshot: dict[str, Any] = {
            "current": "s",
            "outputs": {},
            "visits": {"s": 1},
            "harness_use": {"s": 0},
            "prev_step": None,
            "transcript": [],
            "events": [],
        }
        (run.run_dir / "resume.json").write_text(json.dumps(snapshot))

        outcome = drive(run, run.pipe, stub_invoke(), resumed=snapshot)
        assert outcome["state"] == "completed"

    def test_mismatch_clears_stale_pending_commit_for_same_step(
        self, build: Any, tmp_path: Path
    ) -> None:
        """A stale pending commit for a step whose input changed is cleared."""
        run = build_run(build, {"s": one_step()}, tmp_path)
        task_file = run.run_dir / "s-task-r1.md"
        task_file.write_text("New instructions\n")

        # Pending commit from older attempt
        record: dict[str, Any] = {
            "version": 1,
            "kind": KIND_ADVANCE,
            "step": "s",
            "signal": "S_DONE",
            "harness": "h",
            "task_file": "s-task-r1.md",
            "output": "old output",
            "via": "end",
            "routed_to": "completed",
            "harness_use_after": {},
            "resume_after": {"current": "s", "outputs": {}},
            "transcript_after": [],
            "events_after": [],
        }
        write_pending(run.run_dir, record)

        snapshot: dict[str, Any] = {
            "current": "s",
            "task_file": "s-task-r1.md",
            "task_sha256": "0" * 64,  # Mismatched hash
            "outputs": {"s": "old output"},
            "visits": {"s": 1},
            "harness_use": {"s": 0},
            "prev_step": None,
            "transcript": [],
            "events": [],
        }
        (run.run_dir / "resume.json").write_text(json.dumps(snapshot))

        outcome = drive(run, run.pipe, stub_invoke(), resumed=snapshot)
        assert outcome["state"] == "completed"
        # Since it re-ran from scratch, its output is fresh
        assert "S_DONE" in run.outputs["s"]
