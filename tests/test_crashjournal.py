# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Tests for the crash journal.

Source: ``glide/commit.py``. The journal is what makes an interrupted
completion recoverable: a pending record is written before any durable file is
touched, so a crash at any boundary replays instead of re-invoking the harness.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from builders import HARNESS_A, ledger_of, resume_of, stub_invoke
from glide.commit import COMMIT_VERSION, clear_pending, read_pending, write_pending
from glide.errors import Fail
from glide.recovery import already_completed
from glide.router import drive
from glide.runprep import load_resume
from steps import edge_step, one_step
from test_authority import build_run


class TestCrashJournal:
    """The pending commit, and what a crash at each boundary leaves behind."""

    def test_round_trip(self, tmp_path: Path) -> None:
        """Write then read, with every required key present."""
        record = {
            "version": COMMIT_VERSION,
            "kind": "advance",
            "step": "s",
            "signal": "S_DONE",
            "harness": HARNESS_A,
            "task_file": "s-task-r1.md",
            "resume_after": {"current": "t"},
        }
        write_pending(tmp_path, record)
        assert read_pending(tmp_path) == record

    def test_absent_journal_is_none(self, tmp_path: Path) -> None:
        """No journal is the normal case before the first completion."""
        assert read_pending(tmp_path) is None

    def test_unparseable_journal_stops_the_run(self, tmp_path: Path) -> None:
        """A crashed-mid-commit run must not start over and run the harness again.

        Source: commit.py, "A present-but-unusable journal is treated as a halt, not
        as 'no journal'."
        """
        (tmp_path / ".pending-commit.json").write_text("{not json")
        with pytest.raises(Fail, match="does not parse"):
            read_pending(tmp_path)

    def test_wrong_version_stops_the_run(self, tmp_path: Path) -> None:
        """A future record shape must be refused, not half-replayed."""
        (tmp_path / ".pending-commit.json").write_text(
            json.dumps({"version": 99, "step": "s"})
        )
        with pytest.raises(Fail, match="unsupported version"):
            read_pending(tmp_path)

    def test_a_missing_key_stops_the_run(self, tmp_path: Path) -> None:
        """A record missing its signal or task file cannot be replayed."""
        (tmp_path / ".pending-commit.json").write_text(
            json.dumps({"version": COMMIT_VERSION, "step": "s"})
        )
        with pytest.raises(Fail, match="missing 'signal'"):
            read_pending(tmp_path)

    @pytest.mark.parametrize("key", ["via", "routed_to", "repaired_at"])
    def test_a_provenance_field_that_is_not_text_stops_the_run(
        self, tmp_path: Path, key: str
    ) -> None:
        """The ledger copies these fields, so they must be what a commit writes."""
        record: dict[str, Any] = {
            "version": COMMIT_VERSION,
            "kind": "advance",
            "step": "s",
            "signal": "S_DONE",
            "harness": HARNESS_A,
            "task_file": "s-task-r1.md",
            "resume_after": {"current": "t"},
            key: [],
        }
        write_pending(tmp_path, record)
        with pytest.raises(Fail, match=f"'{key}' is not text"):
            read_pending(tmp_path)

    def test_clearing_a_missing_journal_is_harmless(self, tmp_path: Path) -> None:
        """Recovery clears unconditionally, including on the terminal path."""
        clear_pending(tmp_path)  # must not raise

    def test_a_completed_run_leaves_no_journal(
        self, build: Any, tmp_path: Path
    ) -> None:
        """A cleared journal is what lets the next run start clean."""
        run = build_run(build, {"s": one_step()}, tmp_path)
        drive(run, run.pipe, stub_invoke())
        assert read_pending(run.run_dir) is None

    def test_the_journal_carries_the_output_inline(
        self, build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A reference would be useless exactly when it is needed: after a crash.

        Source: commit.py, "The record carries the **full accepted output**, not a
        reference to it, because the whole point is to survive a crash that cleared
        memory."
        """
        from glide import routelog

        run = build_run(build, {"s": one_step()}, tmp_path)
        seen: dict[str, Any] = {}
        real = routelog.write_pending

        def capture(run_dir: Path, record: dict[str, Any]) -> None:
            """Record the pending commit before handing it to the real writer.

            Args:
                run_dir: The run directory.
                record: The commit about to be journalled.
            """
            seen.update(record)
            real(run_dir, record)

        # Patched for the whole drive, not just the invocation: the journal is
        # written after the harness returns.
        monkeypatch.setattr(routelog, "write_pending", capture)
        drive(run, run.pipe, stub_invoke())
        flat = " ".join(seen["output"].split())
        assert "S_DONE" in flat
        assert seen["task_file"] == "s-task-r1.md"


class TestRoundAwareRecovery:
    """A ledger entry proves its own round, not a later one.

    Source: recovery.py, "A ledger entry from an earlier round proves that
    round, not this one, so a count mismatch leaves the step to run instead of
    routing to the old round's target." The entry already records ``visits``
    (ledger.py), so the round needs no schema change.
    """

    def test_an_entry_from_a_different_round_does_not_route(
        self, build: Any, tmp_path: Path
    ) -> None:
        """A later round re-runs; the matching round still routes."""
        run = build_run(build, {"s": one_step()}, tmp_path)
        drive(run, run.pipe, stub_invoke())
        entry = ledger_of(run.run_dir)["steps"]["s"]
        assert entry["visits"] == 1
        sha = ledger_of(run.run_dir)["steps"]["s"]["task_sha256"]
        run.visits["s"] = 2
        assert already_completed(run, "s", 2, sha) is None
        assert already_completed(run, "s", 1, sha) is not None

    def test_an_unprovable_entry_still_re_runs(
        self, build: Any, tmp_path: Path
    ) -> None:
        """An entry whose output no longer matches is never trusted."""
        run = build_run(build, {"s": one_step()}, tmp_path)
        drive(run, run.pipe, stub_invoke())
        sha = ledger_of(run.run_dir)["steps"]["s"]["task_sha256"]
        run.outputs["s"] = "rewritten after the fact"
        assert already_completed(run, "s", 1, sha) is None

    def test_a_crash_during_round_two_resumes_at_round_two(
        self, build: Any, tmp_path: Path
    ) -> None:
        """The earlier round's entry must not route the run to its old target."""
        steps = {
            "approver": {
                "record_as": "A",
                "bindings": {"X": "work"},
                "max_rounds": 4,
                "on_exhausted": "rejected",
                "when": {"A_DONE": "reviewer"},
            },
            "reviewer": {
                "record_as": "R",
                "bindings": {"X": "work"},
                "max_rounds": 4,
                "on_exhausted": "rejected",
                "when": {"R_DONE": "approver"},
            },
        }
        run = build_run(build, steps, tmp_path, ends=["completed", "rejected"])
        base = stub_invoke({"approver": "A_DONE", "reviewer": "R_DONE"})
        attempts: dict[str, int] = {"approver": 0, "reviewer": 0}

        def invoke(
            harness: str,
            task_path: Path,
            log_path: Path,
            *,
            sid: str | None = None,
            nonce: str | None = None,
            **kwargs: Any,
        ) -> tuple[str, dict[str, Any]]:
            step = str(sid)
            attempts[step] = attempts.get(step, 0) + 1
            if step == "approver" and attempts[step] == 2:
                # Round two crashed mid-run: the log never signals.
                log_path.write_text("round two crashed mid-write\n")
                return log_path.read_text(), {}
            return base(harness, task_path, log_path, sid=sid, nonce=nonce, **kwargs)

        with pytest.raises(Fail, match="missing expected signal"):
            drive(run, run.pipe, invoke)
        snapshot = resume_of(run.run_dir)
        assert snapshot["current"] == "approver"

        outcome = drive(run, run.pipe, invoke, snapshot)
        # The resumed run re-enters approver, not the old round's reviewer.
        assert outcome["events"][0]["step"] == "approver"


class TestPendingEdgeIntoEndState:
    """A replayed commit that routes into an end state finishes the run.

    Source: recovery.py ``replay``. A crash after the commit's pending record
    was written leaves ``resume.json`` pointing at the end state. Resume must
    return the finished result, not look the end state up as a step.
    """

    def test_a_replayed_edge_into_an_end_state_finishes_the_run(
        self, build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The crash leaves the pending record; the replay ends at the end state."""
        from glide import routelog

        steps = {"a": edge_step(A_DONE="completed")}
        run = build_run(build, steps, tmp_path)

        def crash(run_dir: Path) -> None:
            """Stop after the pending record is written, before it is cleared.

            Args:
                run_dir: The run directory.

            Raises:
                RuntimeError: Always, to simulate a crash at that boundary.
            """
            raise RuntimeError(f"crash before clearing {run_dir}")

        monkeypatch.setattr(routelog, "clear_pending", crash)
        with pytest.raises(RuntimeError, match="crash before clearing"):
            drive(run, run.pipe, stub_invoke())
        assert read_pending(run.run_dir) is not None
        monkeypatch.undo()

        resumed = build_run(build, steps, tmp_path)
        outcome = drive(resumed, resumed.pipe, stub_invoke(), resume_of(run.run_dir))
        assert outcome["state"] == "completed"
        assert read_pending(run.run_dir) is None


class TestCrashAfterLedgerWrite:
    """A crash between the ledger write and the resume write can be resumed.

    Source: commit.py `apply_pending`. The ledger is written first, then the resume
    snapshot. The stale pre-invocation snapshot has no output for the step, so resume
    must verify the ledger against the pending commit's outputs, not the snapshot's.
    """

    def test_resume_replays_a_commit_whose_ledger_entry_was_written(
        self, build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The pending commit is replayed, the harness is not run again for `a`."""
        from glide import commit

        steps = {"a": edge_step(A_DONE="b"), "b": one_step()}
        run = build_run(build, steps, tmp_path)
        run.persist_rotation = False
        real_write = commit.write_json_atomic

        def crash_before_resume(path: Path, data: Any, **options: Any) -> None:
            """Write everything except the resume snapshot, then crash.

            Args:
                path: The file to write.
                data: Its contents.
                **options: The writer's own options.

            Raises:
                RuntimeError: When the file is the resume snapshot.
            """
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
        snapshot = load_resume(
            resumed, SimpleNamespace(resume=True, from_step=None, fresh=False)
        )
        assert snapshot is not None
        outcome = drive(resumed, resumed.pipe, stub_invoke({"b": "B_DONE"}), snapshot)
        assert outcome["state"] == "completed"
        assert [event["step"] for event in outcome["events"]] == ["a", "b"]
        assert read_pending(run.run_dir) is None
