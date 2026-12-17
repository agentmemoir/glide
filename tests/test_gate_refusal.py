# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A step with a post_step hook is recorded done only after that hook passes.

Source: ``glide/markdone.py``, the completion that auto-repair and ``--mark-done``
share, and ``glide/repair.py``. Issues: agentmemoir/glide#88 and #106.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from builders import stub_invoke
from glide.errors import Fail, HookFailure
from glide.hooks import resolve_hooks
from glide.markdone import mark_done
from glide.recovery import REPAIR_PENDING
from glide.router import drive
from steps import one_step
from test_authority import build_run

# The per-invocation nonce the repair evidence must match.
NONCE = "abc123"


def _snapshot(current: str) -> dict[str, Any]:
    """Build a minimal typed resume snapshot with no saved output."""
    return {
        "current": current,
        "outputs": {},
        "visits": {current: 1},
        "harness_use": {current: 0},
        "prev_step": None,
        "transcript": [],
        "events": [],
        "task_file": f"{current}-task-r1.md",
        "task_sha256": _task_sha(),
    }


def _task_text() -> str:
    """Return the task file a finished attempt leaves, byte for byte."""
    return (
        "Do the work.\n\n"
        f"## Signal nonce for this invocation: `{NONCE}`\n\n"
        "Append this nonce as a separate token after your signal word.\n"
    )


def _task_sha() -> str:
    """Return the hash of the task file, which a pre-invocation snapshot records."""
    return hashlib.sha256(_task_text().encode()).hexdigest()


def _finished(run: Any, step_id: str, signal: str) -> None:
    """Write the task snapshot and run log a finished, unsignalled attempt leaves."""
    task = _task_text()
    (run.run_dir / f"{step_id}-task-r1.md").write_text(task)
    (run.run_dir / f"{step_id}-task-r1.log").write_text(f"work\n{signal} {NONCE}\n")


def _gated(build: Any, tmp_path: Path, hooks: dict[str, Any]) -> Any:
    """Return a one-step run with the given hooks and a resume state at its step."""
    run = build_run(build, {"s": one_step()}, tmp_path)
    run.hooks = resolve_hooks(hooks, tmp_path / "absent.toml")
    (run.run_dir / "resume.json").write_text(json.dumps(_snapshot("s")))
    return run


def _resume(run: Any) -> dict[str, Any]:
    """Read the resume state the way the next invocation does."""
    return json.loads((run.run_dir / "resume.json").read_text())


def _forbid_harness(*_: Any, **__: Any) -> Any:
    """Fail the test if a harness is launched for a step that already finished."""
    raise AssertionError("no harness may run for a finished step")


class TestCrashBeforePostStep:
    """A finished step with no completion record is recorded only through its hook."""

    def test_auto_repair_does_not_complete_a_step_whose_hook_refuses(
        self, build: Any, tmp_path: Path
    ) -> None:
        """The hook runs on the repair path, refuses, and the step stays open."""
        run = _gated(build, tmp_path, {"post_step": ["false"]})
        _finished(run, "s", "S_DONE")
        with pytest.raises(HookFailure):
            drive(run, run.pipe, _forbid_harness, resumed=_resume(run))
        assert not (run.run_dir / "repair.json").exists()

    def test_auto_repair_runs_the_hook_before_it_records_the_step(
        self, build: Any, tmp_path: Path
    ) -> None:
        """A passing hook runs once on the repair tick, before the step is recorded."""
        run = _gated(build, tmp_path, {"post_step": ["true"]})
        _finished(run, "s", "S_DONE")
        outcome = drive(run, run.pipe, _forbid_harness, resumed=_resume(run))
        assert outcome["state"] == REPAIR_PENDING
        assert [record.point for record in run.hook_log] == ["post_step"]


class TestMarkDone:
    """The operator's completion path runs the same gate."""

    def test_mark_done_refuses_a_step_whose_hook_refuses(
        self, build: Any, tmp_path: Path
    ) -> None:
        """A refused hook stops mark-done before the step is recorded."""
        run = _gated(build, tmp_path, {"post_step": ["false"]})
        _finished(run, "s", "S_DONE")
        with pytest.raises(Fail, match="post_step"):
            mark_done(run, "s", "S_DONE")


class TestRefusedThenPassing:
    """A refused hook holds the step until a later attempt passes it."""

    def test_a_refused_hook_stops_the_run_until_it_passes(
        self, build: Any, tmp_path: Path
    ) -> None:
        """The harness ran once; the later passing hook completes the step."""
        run = _gated(build, tmp_path, {"post_step": ["false"]})
        with pytest.raises(HookFailure):
            drive(run, run.pipe, stub_invoke(), resumed=_resume(run))
        run.hooks = resolve_hooks({"post_step": ["true"]}, tmp_path / "absent.toml")
        repaired = drive(run, run.pipe, _forbid_harness, resumed=_resume(run))
        assert repaired["state"] == REPAIR_PENDING
        finished = drive(run, run.pipe, _forbid_harness, resumed=_resume(run))
        assert finished["state"] == "completed"
