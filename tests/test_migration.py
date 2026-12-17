# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Tests for backfilling a ledger that predates attempt authority.

Source: ``glide/migration.py``. Only an *unambiguous* history is backfilled;
everything else is reported with the exact recovery command, because a wrong
guess looks authoritative and is worse than no answer.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from builders import HARNESS_A
from conftest import ledger_of
from glide.migration import audit, migrate
from steps import one_step
from test_authority import build_run


class TestMigration:
    """Backfilling a ledger that predates attempt authority."""

    def _legacy(self, run_dir: Path, *, visits: int | None, candidates: int) -> None:
        """Write a pre-authority ledger and its candidate task files.

        Args:
            run_dir: The run directory.
            visits: The recorded visit count, or ``None`` for no count.
            candidates: How many task files to write.
        """
        for index in range(1, candidates + 1):
            (run_dir / f"s-task-r{index}.md").write_text(f"attempt {index}")
        entry: dict[str, Any] = {"signal": "S_DONE", "harness": HARNESS_A}
        if visits is not None:
            entry["visits"] = visits
        (run_dir / "ledger.json").write_text(
            json.dumps({"order": ["s"], "steps": {"s": entry}})
        )

    def test_a_visit_count_selects_deterministically(self, tmp_path: Path) -> None:
        """The recorded count names the attempt that completed."""
        self._legacy(tmp_path, visits=2, candidates=2)
        report = migrate(tmp_path)
        assert report["migrated"] == ["s"]
        entry = ledger_of(tmp_path)["steps"]["s"]
        assert entry["task_file"] == "s-task-r2.md"
        assert entry["authoritative"] is True

    def test_a_single_candidate_is_deterministic(self, tmp_path: Path) -> None:
        """One candidate cannot be ambiguous."""
        self._legacy(tmp_path, visits=None, candidates=1)
        assert migrate(tmp_path)["migrated"] == ["s"]

    def test_ambiguity_is_reported_not_guessed(self, tmp_path: Path) -> None:
        """Guessing which attempt completed is the one error this prevents.

        Source: migration.py, "Anything else fails closed with the exact recovery
        command, because guessing which attempt completed is precisely the error
        the ledger exists to prevent — and a wrong guess is worse than no answer,
        since it looks authoritative."
        """
        self._legacy(tmp_path, visits=None, candidates=3)
        report = migrate(tmp_path)
        assert report["migrated"] == []
        assert report["ambiguous"][0]["recovery"].startswith("--mark-done")

    def test_the_audit_changes_nothing(self, tmp_path: Path) -> None:
        """A read-only context must never mutate run state."""
        self._legacy(tmp_path, visits=2, candidates=2)
        before = (tmp_path / "ledger.json").read_text()
        audit(tmp_path)
        assert (tmp_path / "ledger.json").read_text() == before

    def test_an_absent_ledger_is_reported(self, tmp_path: Path) -> None:
        """A run with no ledger has nothing to audit."""
        assert "no ledger.json" in audit(tmp_path)["errors"][0]

    def test_superseded_files_are_recorded(self, tmp_path: Path) -> None:
        """Older attempts stay on disk and are listed, never deleted."""
        self._legacy(tmp_path, visits=2, candidates=2)
        migrate(tmp_path)
        entry = ledger_of(tmp_path)["steps"]["s"]
        assert entry["superseded_task_files"] == ["s-task-r1.md"]
        assert (tmp_path / "s-task-r1.md").is_file()


class TestMigratedAuthority:
    """A backfilled entry passes the same authority check as a live completion."""

    def test_a_migrated_entry_passes_the_authority_check(
        self, build: Any, tmp_path: Path
    ) -> None:
        """The raw harness id is not a display name, so it must not be stored as one."""
        run = build_run(build, {"s": one_step()}, tmp_path)
        TestMigration()._legacy(run.run_dir, visits=1, candidates=1)
        assert migrate(run.run_dir)["migrated"] == ["s"]
        assert "agent" not in ledger_of(run.run_dir)["steps"]["s"]
        assert run.prove_authority("s") is not None
