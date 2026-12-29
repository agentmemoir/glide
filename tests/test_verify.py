# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Tests for re-proving the ledger against the current state.

Source: ``glide/ledger.py``. A ledger that is only *read* is a ledger that
cannot detect a doctored run directory, so on resume every entry is checked
again — with two deliberate exemptions, each for a stated reason.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from builders import ledger_of, stub_invoke
from glide.errors import Fail
from glide.ledger import verify_ledger
from glide.router import drive
from steps import one_step
from test_authority import build_run


class TestVerification:
    """Re-proving every entry against the current state."""

    def test_a_lost_output_fails_verification(self, build: Any, tmp_path: Path) -> None:
        """A completed step whose output vanished cannot be re-proven."""
        run = build_run(build, {"s": one_step()}, tmp_path)
        drive(run, run.pipe, stub_invoke())
        with pytest.raises(Fail, match="output is gone"):
            verify_ledger(run, {}, may_unpin=None)

    def test_a_changed_output_fails_verification(
        self, build: Any, tmp_path: Path
    ) -> None:
        """The record pins what the step produced."""
        run = build_run(build, {"s": one_step()}, tmp_path)
        drive(run, run.pipe, stub_invoke())
        with pytest.raises(Fail, match="output changed"):
            verify_ledger(run, {"s": "different"}, may_unpin=None)

    def test_a_changed_artifact_fails_verification(
        self, build: Any, tmp_path: Path
    ) -> None:
        """An artifact hash is a pin, not a note."""
        steps = {"s": one_step(require_file="out.json")}
        run = build_run(build, steps, tmp_path)
        original = stub_invoke()

        def invoke(*args: Any, **kwargs: Any) -> tuple[str, dict[str, Any]]:
            Path(args[2]).parent.joinpath("out.json").write_text(json.dumps({"a": 1}))
            return original(*args, **kwargs)

        drive(run, run.pipe, invoke)
        (run.run_dir / "out.json").write_text(json.dumps({"a": 2}))
        with pytest.raises(Fail, match="artifact out.json changed"):
            verify_ledger(run, run.outputs, may_unpin=None)

    def test_a_snapshot_source_is_exempt_from_the_pin(
        self, build: Any, tmp_path: Path
    ) -> None:
        """A later step intentionally rewrites it; the `to` backup versions it.

        Source: ledger.py, "Files that a later step intentionally rewrites (a
        snapshot's ``from``) are exempt from the artifact pin, because their
        history is versioned by the snapshot's ``to`` backup instead."
        """
        steps = {
            "s": one_step(require_file="out.json"),
            "t": {
                "record_as": "T",
                "bindings": {"X": "work"},
                "snapshot": {"from": "out.json", "to": "out.before.json"},
                "end": "completed",
            },
        }
        run = build_run(build, steps, tmp_path)
        original = stub_invoke({"s": "S_DONE", "t": "T_DONE"})

        def invoke(*args: Any, **kwargs: Any) -> tuple[str, dict[str, Any]]:
            if kwargs.get("sid") == "s":
                Path(args[2]).parent.joinpath("out.json").write_text('{"a": 1}')
            return original(*args, **kwargs)

        drive(run, run.pipe, invoke)
        (run.run_dir / "out.json").write_text('{"a": 2}')
        verify_ledger(run, run.outputs, may_unpin=None)  # must not raise

    def test_the_resumed_step_is_exempt_from_the_output_pin(
        self, build: Any, tmp_path: Path
    ) -> None:
        """Its saved output is the interrupted attempt, and it is about to re-run.

        Source: ledger.py, "The step being resumed is exempt from the output pin."
        """
        run = build_run(build, {"s": one_step()}, tmp_path)
        drive(run, run.pipe, stub_invoke())
        verify_ledger(run, run.outputs, current="s", may_unpin=None)  # must not raise

    def test_a_moved_commit_is_advisory(
        self, build: Any, tmp_path: Path, monkeypatch: Any
    ) -> None:
        """A moved pin is evidence, not a proof, so it never stops a resume.

        Source: decision 1.1. Content hashes prove a step; git history does not.
        """
        run = build_run(build, {"s": one_step()}, tmp_path)
        drive(run, run.pipe, stub_invoke())
        ledger = ledger_of(run.run_dir)
        ledger["steps"]["s"]["git_head"] = "a" * 40
        (run.run_dir / "ledger.json").write_text(json.dumps(ledger))

        def fake_head(repo: Path) -> str | None:
            return "b" * 40

        monkeypatch.setattr("glide.ledger.git_head", fake_head)
        verify_ledger(run, run.outputs, may_unpin=None)  # must not raise
