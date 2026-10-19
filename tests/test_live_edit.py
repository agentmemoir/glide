# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A live edit of ``harnesses.json`` is honored without a write-back.

Source: ``glide/runner_app.py``, ``glide/plankeep.py``. The map is written
only where the rules allow, so a run over an existing map leaves its bytes
untouched, and an edit made between two rounds of a loop takes effect at the
round boundary. The keep-and-retry scenarios live in
``tests/test_fresh_keep.py``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from builders import HARNESS_A, HARNESS_B, ledger_of, stub_invoke, write_stage
from conftest import run_args, run_for, stub_engine
from glide.cliparse import EXIT_CONFIG, EXIT_OK, EXIT_TERMINAL
from glide.runner_app import execute
from steps import one_step


class TestNoWriteBack:
    """A saved map is never replaced by the driver."""

    def test_a_run_leaves_the_saved_bytes_untouched(
        self, build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The second run over an existing map writes nothing."""
        path = build({"s": one_step()})
        stub_engine(monkeypatch)
        run = run_for(path)
        assert execute(run, run_args()) == EXIT_OK
        saved = (run.run_dir / "harnesses.json").read_bytes()
        (run.run_dir / "run.json").unlink()
        assert execute(run, run_args()) == EXIT_OK
        assert (run.run_dir / "harnesses.json").read_bytes() == saved


class TestRoundEdit:
    """An edit between two rounds takes effect at the round boundary."""

    def test_round_one_keeps_the_old_id_and_round_two_runs_the_edit(
        self,
        build: Any,
        tmp_path: Path,
        all_installed: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The running process honors the edit and never writes the file back."""
        steps = {
            "loop": {
                "record_as": "L",
                "bindings": {"X": "work"},
                "max_rounds": 2,
                "on_exhausted": "rejected",
                "when": {"L_DONE": "loop"},
            }
        }
        path = build(steps, ends=["completed", "rejected"])
        write_stage(
            path.parent / "stages",
            "loop.md",
            harnesses=[HARNESS_A, HARNESS_B],
            placeholders=["X"],
        )
        stub_engine(monkeypatch)
        run = run_for(path)
        seen: list[str] = []
        base = stub_invoke({"loop": "L_DONE"})
        plan_file = run.run_dir / "harnesses.json"
        edited: dict[str, Any] = {}

        def invoke(
            harness: str,
            task_path: Path,
            log_path: Path,
            *,
            sid: str | None = None,
            nonce: str | None = None,
            **kwargs: Any,
        ) -> tuple[str, dict[str, Any]]:
            seen.append(harness)
            if len(seen) == 1:
                # The owner edits only the harness id while round one runs.
                record = json.loads(plan_file.read_text())
                record["steps"]["loop"]["harness"] = HARNESS_B
                edited.update(record)
                plan_file.write_text(json.dumps(record))
            return base(harness, task_path, log_path, sid=sid, nonce=nonce, **kwargs)

        monkeypatch.setattr("glide.invoke.invoke", invoke)
        assert execute(run, run_args()) == EXIT_TERMINAL

        assert seen == [HARNESS_A, HARNESS_B]
        outcome = json.loads((run.run_dir / "run.json").read_text())
        by_round = [event["harness"] for event in outcome["events"]]
        assert by_round == [HARNESS_A, HARNESS_B]
        # The ledger keeps one row per step: the last accepted round. Round 1's
        # old id lives in the event and transcript above; the final row names
        # the edited id the second round ran.
        record = ledger_of(run.run_dir)["steps"]["loop"]
        assert (record["harness"], record["visits"]) == (HARNESS_B, 2)
        # No write-back: the file's bytes are exactly the owner's edit.
        assert json.loads(plan_file.read_text()) == edited

    def test_an_edit_during_a_failing_run_survives_the_fresh_retry(
        self, build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The terminal-retry scenario: edit mid-run, fail, retry with --fresh."""
        steps = {
            "loop": {
                "record_as": "L",
                "bindings": {"X": "work"},
                "max_rounds": 2,
                "on_exhausted": "rejected",
                "when": {"L_DONE": "loop"},
            }
        }
        path = build(steps, ends=["completed", "rejected"])
        write_stage(
            path.parent / "stages",
            "loop.md",
            harnesses=[HARNESS_A, HARNESS_B],
            placeholders=["X"],
        )
        stub_engine(monkeypatch)
        run = run_for(path)
        attempts = {"loop": 0}
        seen: list[str] = []
        base = stub_invoke({"loop": "L_DONE"})
        plan_file = run.run_dir / "harnesses.json"

        def invoke(
            harness: str,
            task_path: Path,
            log_path: Path,
            *,
            sid: str | None = None,
            nonce: str | None = None,
            **kwargs: Any,
        ) -> tuple[str, dict[str, Any]]:
            seen.append(harness)
            attempts["loop"] += 1
            if attempts["loop"] == 2:
                # The owner edits the harness while round two is running, and
                # the attempt then dies without a signal.
                record = json.loads(plan_file.read_text())
                record["steps"]["loop"]["harness"] = HARNESS_B
                plan_file.write_text(json.dumps(record))
                log_path.write_text("round two died mid-write\n")
                return log_path.read_text(), {}
            return base(harness, task_path, log_path, sid=sid, nonce=nonce, **kwargs)

        monkeypatch.setattr("glide.invoke.invoke", invoke)
        assert execute(run, run_args()) == EXIT_CONFIG
        row = ledger_of(run.run_dir)["steps"]["loop"]
        assert (row["harness"], row["visits"]) == (HARNESS_A, 1)

        # A fresh Run object, as a new CLI process would build: the crashed
        # attempt's visit counts do not carry over.
        retry = run_for(path)
        assert execute(retry, run_args(fresh=True)) == EXIT_TERMINAL
        kept = json.loads((run.run_dir / "harnesses.json").read_text())
        assert kept["steps"]["loop"]["harness"] == HARNESS_B
        assert seen == [HARNESS_A, HARNESS_A, HARNESS_B, HARNESS_B]
        assert ledger_of(run.run_dir)["steps"]["loop"]["harness"] == HARNESS_B
