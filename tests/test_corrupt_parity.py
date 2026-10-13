# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Corrupt-shape parity: wrong-shape maps fail closed with pinned messages.

Source: adversarial review of PR #10. The strict-typing rewrite narrows every
decoded value at the boundary. Absent optional maps read as empty; present but
wrong-shape maps raise. These tests pin that contract so a future refactor
cannot turn a crash into a silent skip or change a message unnoticed.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from glide.commit import apply_pending
from glide.errors import Fail
from glide.jsonio import as_record, maybe_record, nested_record
from glide.ledger import note_completion
from glide.migration import audit
from glide.plan import decide_plan


def _pending_run(tmp_path: Path) -> Any:
    """A minimal run stub for apply_pending."""
    return SimpleNamespace(
        outputs={},
        visits={},
        harness_use={},
        run_dir=tmp_path,
        prev_step=None,
        persist_rotation=False,
        rotation_key="",
    )


def _note_stub() -> Callable[..., None]:
    """A completion recorder that keeps nothing."""

    def _note(*args: Any, **kwargs: Any) -> None:
        return None

    return _note


def _no_save() -> None:
    return None


def _display_name(step_id: str, harness: str) -> str:
    """A stub display name for ledger tests."""
    return "H"


class TestCommitBadCounts:
    """Wrong-shape resume maps raise bad counts, absent maps default empty."""

    def test_visits_string_is_bad_counts(self, tmp_path: Path) -> None:
        """A visits block that is not a mapping is unusable counts."""
        run = _pending_run(tmp_path)
        record: dict[str, Any] = {
            "step": "s",
            "resume_after": {"visits": "oops", "harness_use": {}},
        }
        with pytest.raises(Fail, match="bad counts"):
            apply_pending(run, record, _note_stub(), _no_save)

    def test_harness_use_list_is_bad_counts(self, tmp_path: Path) -> None:
        """A harness_use block that is not a mapping is unusable counts."""
        run = _pending_run(tmp_path)
        record: dict[str, Any] = {
            "step": "s",
            "resume_after": {"visits": {}, "harness_use": ["x"]},
        }
        with pytest.raises(Fail, match="bad counts"):
            apply_pending(run, record, _note_stub(), _no_save)

    def test_outputs_string_is_bad_counts(self, tmp_path: Path) -> None:
        """A outputs block that is not a mapping is unusable counts."""
        run = _pending_run(tmp_path)
        record: dict[str, Any] = {
            "step": "s",
            "resume_after": {"outputs": "oops", "visits": {}, "harness_use": {}},
        }
        with pytest.raises(Fail, match="bad counts"):
            apply_pending(run, record, _note_stub(), _no_save)

    def test_absent_maps_default_empty(self, tmp_path: Path) -> None:
        """Absent maps are normal state and apply without raising."""
        run = _pending_run(tmp_path)
        record: dict[str, Any] = {
            "step": "s",
            "signal": "S_DONE",
            "harness": "h",
            "resume_after": {"current": "t"},
        }
        applied = apply_pending(run, record, _note_stub(), _no_save)
        assert applied.get("current") == "t"
        assert run.outputs == {}
        assert run.visits == {}
        assert run.harness_use == {}


class TestCommitRotationMerge:
    """A replayed commit must never lower the durable counters."""

    def test_a_pending_snapshot_does_not_rewind_counts(self, tmp_path: Path) -> None:
        """Replay merges into the run's counters, it does not replace them.

        Source: follow-up to issue #43. ``recovery.restore`` max-merges the
        durable counters, then ``replay`` applies the pending commit. A straight
        assignment discarded that merge, so a pending snapshot behind the
        durable file rewound rotation and a later run re-picked a model already
        used.
        """
        run = _pending_run(tmp_path)
        run.harness_use = {"s": 9}
        record: dict[str, Any] = {
            "step": "t",
            "signal": "T_DONE",
            "harness": "h",
            "resume_after": {
                "current": "u",
                "visits": {},
                "harness_use": {"s": 2, "t": 1},
            },
        }
        apply_pending(run, record, _note_stub(), _no_save)
        assert run.harness_use == {"s": 9, "t": 1}


class TestFailClosedReads:
    """Corrupt optional blocks raise instead of reading as empty."""

    def test_note_completion_rejects_string_snapshot(self, tmp_path: Path) -> None:
        """A step snapshot that is not a mapping is corruption, not absence."""
        run: Any = SimpleNamespace(
            run_dir=tmp_path,
            steps={"s": {"snapshot": "oops"}},
            visits={},
            outputs={},
            repo=tmp_path,
            display_name=_display_name,
        )
        with pytest.raises(Fail, match="step snapshot"):
            note_completion(run, "s", "S_DONE", "h")

    def test_decide_plan_rejects_string_steps(self) -> None:
        """Saved plan steps that are not a mapping must raise, not replan."""
        run: Any = SimpleNamespace(
            run_id="r",
            pipe_path=None,
            rotation_key="k",
            steps={},
        )
        with pytest.raises(Fail, match="saved plan steps"):
            decide_plan(
                run,
                saved={"steps": "oops"},
                lookup=lambda _name: None,
            )

    def test_audit_reports_string_order(self, tmp_path: Path) -> None:
        """A ledger order that is not a list reports an error, not a crash."""
        (tmp_path / "ledger.json").write_text(json.dumps({"order": "s", "steps": {}}))
        report = audit(tmp_path)
        assert report["errors"] != []


class TestHelperContract:
    """The kept narrowing helpers: absent is empty, corrupt raises."""

    def test_as_record_absent_is_none(self) -> None:
        assert as_record(None, "field") is None

    def test_as_record_wrong_shape_raises(self) -> None:
        with pytest.raises(Fail, match="field"):
            as_record("oops", "field")

    def test_maybe_record_non_mapping_is_none(self) -> None:
        assert maybe_record("oops") is None
        assert maybe_record(None) is None

    def test_nested_record_absent_is_empty(self) -> None:
        assert nested_record({}, "missing", "label") == {}

    def test_nested_record_wrong_shape_raises(self) -> None:
        with pytest.raises(Fail, match="label"):
            nested_record({"k": "oops"}, "k", "label")
