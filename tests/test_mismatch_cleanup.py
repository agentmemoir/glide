# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A task-hash mismatch on resume must not delete an artifact the ledger pins.

Source: `glide/recovery.py` `_clean_step_scratch`. A loop step's first round is
completed and pins its `require_file`. If its next round's task file changes before
resume, the cleanup used to unlink that file and the ledger check then failed.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from builders import stub_invoke
from conftest import resume_of
from glide.router import drive
from test_authority import build_run

SNAPSHOT = {"from": "draft.txt", "to": "before.txt"}


def _writer(crash_at: int | None) -> Any:
    """Return a harness stub that writes `f.json` and signals, crashing on one call.

    Args:
        crash_at: The 1-based call that raises before doing any work, or `None`.

    Returns:
        A callable matching the router's `invoke` signature.
    """
    original = stub_invoke({"s": "S_DONE"})
    calls: list[int] = []

    def invoke(*args: Any, **kwargs: Any) -> tuple[str, dict[str, Any]]:
        calls.append(1)
        if crash_at == len(calls):
            raise RuntimeError("simulated crash")
        Path(args[2]).parent.joinpath("f.json").write_text('{"x": 1}')
        return original(*args, **kwargs)

    return invoke


def test_mismatch_cleanup_keeps_an_artifact_pinned_by_an_earlier_round(
    build: Any, tmp_path: Path
) -> None:
    """Resume after an edited task keeps round one's `f.json` and finishes the loop."""
    steps = {
        "s": {
            "record_as": "S",
            "bindings": {"X": "work"},
            "require_file": "f.json",
            "max_rounds": 2,
            "on_exhausted": "rejected",
            "when": {"S_DONE": "s"},
        }
    }
    run = build_run(build, steps, tmp_path, ends=["completed", "rejected"])
    with pytest.raises(RuntimeError, match="simulated crash"):
        drive(run, run.pipe, _writer(crash_at=2))
    snapshot = resume_of(run.run_dir)
    assert snapshot["current"] == "s"
    (run.run_dir / str(snapshot["task_file"])).write_text("edited after the crash")

    resumed = build_run(build, steps, tmp_path, ends=["completed", "rejected"])
    outcome = drive(resumed, resumed.pipe, _writer(crash_at=None), snapshot)
    assert outcome["state"] == "rejected"


def test_a_source_absent_on_the_first_visit_is_copied_on_a_later_one(
    build: Any, tmp_path: Path
) -> None:
    """No source, no copy: the first visit that finds `snapshot.from` takes it."""
    steps = {
        "s": {
            "record_as": "S",
            "bindings": {"X": "work"},
            "snapshot": SNAPSHOT,
            "max_rounds": 2,
            "on_exhausted": "rejected",
            "when": {"S_DONE": "s"},
        }
    }
    run = build_run(build, steps, tmp_path, ends=["completed", "rejected"])
    copy = run.run_dir / "before.txt"
    copied: list[bool] = []
    signal = stub_invoke({"s": "S_DONE"})

    def invoke(*args: Any, **kwargs: Any) -> Any:
        """Write the source, which does not exist before the first call."""
        copied.append(copy.is_file())
        (run.run_dir / "draft.txt").write_text(f"round {len(copied)}")
        return signal(*args, **kwargs)

    outcome = drive(run, run.pipe, invoke)

    assert (outcome["state"], copied) == ("rejected", [False, True])
    assert copy.read_text() == "round 1"
