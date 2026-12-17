# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Provenance checks use the display name the step's own stage declares.

Source: run.py (prove_authority) and runharness.py (display_name). One harness
named differently by two stages must verify for each of them.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from builders import HARNESS_A, NAMES, stage_text, stub_invoke
from glide.pipeline import load
from glide.plan import plan_harnesses
from glide.router import drive
from glide.run import Run


def _steps() -> dict[str, Any]:
    return {
        "s": {
            "record_as": "S",
            "bindings": {"X": "work"},
            "when": {"S_DONE": "t"},
        },
        "t": {"record_as": "T", "bindings": {"X": "work"}, "end": "completed"},
    }


def test_each_stage_verifies_with_its_own_display_name(
    build: Any, tmp_path: Path
) -> None:
    """Stage t names the shared harness differently from stage s."""
    path = build(_steps())
    stages = path.parent / "stages"
    other = stage_text(name="stage_t", harnesses=[HARNESS_A], placeholders=["X"])
    (stages / "t.md").write_text(
        other.replace(NAMES[HARNESS_A], "Beta Two"), encoding="utf-8"
    )
    pipe = load(path)
    run_dir = tmp_path / "rd"
    run_dir.mkdir()
    run = Run(pipe, tmp_path, {"run_number": 1}, run_dir, tmp_path, "rk")
    run.plan, _changed = plan_harnesses(run, lookup=lambda name: f"/stub/{name}")

    outcome = drive(run, run.pipe, stub_invoke({"s": "S_DONE", "t": "T_DONE"}))
    assert outcome["state"] == "completed"
    assert run.prove_authority("s") is not None
    assert run.prove_authority("t") is not None
