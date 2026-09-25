# Copyright 2026 Agent Memoir Developers (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Tests for the crash journal.

Source: ``glide/commit.py``. The journal is what makes an interrupted
completion recoverable: a pending record is written before any durable file is
touched, so a crash at any boundary replays instead of re-invoking the harness.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from builders import HARNESS_A, stub_invoke
from glide.commit import COMMIT_VERSION, clear_pending, read_pending, write_pending
from glide.errors import Fail
from glide.router import drive
from steps import one_step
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
