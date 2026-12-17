# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A refused post_step gate blocks every later completion of its step.

Source: ``glide/gate.py``, ``glide/repair.py``, ``glide/markdone.py``.
Issue: agentmemoir/glide#88.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from builders import stub_invoke
from glide.errors import Fail, HookFailure
from glide.hooks import resolve_hooks
from glide.markdone import mark_done
from glide.router import drive
from steps import one_step
from test_authority import build_run

# The refused-gate record the fix writes beside the resume state.
GATE_FILENAME = "gate.json"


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
    }


def _gated(build: Any, tmp_path: Path, hooks: dict[str, Any]) -> Any:
    """Return a one-step run whose post_step gate is ``hooks``."""
    run = build_run(build, {"s": one_step()}, tmp_path)
    run.hooks = resolve_hooks(hooks, tmp_path / "absent.toml")
    (run.run_dir / "resume.json").write_text(json.dumps(_snapshot("s")))
    return run


def _resume(run: Any) -> dict[str, Any]:
    """Read the resume state the way the next invocation does."""
    return json.loads((run.run_dir / "resume.json").read_text())


class TestRefusedPostStep:
    """A post_step refusal leaves the step open until its gate passes."""

    def test_the_next_attempt_runs_the_gate_again_instead_of_repairing(
        self, build: Any, tmp_path: Path
    ) -> None:
        """A refused step is re-run; auto-repair never completes it from evidence."""
        run = _gated(build, tmp_path, {"post_step": ["false"]})
        with pytest.raises(HookFailure):
            drive(run, run.pipe, stub_invoke(), resumed=_resume(run))

        launched: list[str] = []
        inner = stub_invoke()

        def invoke(harness: str, task_path: Path, log_path: Path, **kwargs: Any) -> Any:
            launched.append(harness)
            return inner(harness, task_path, log_path, **kwargs)

        with pytest.raises(HookFailure):
            drive(run, run.pipe, invoke, resumed=_resume(run))
        assert launched, "the next attempt must run the step and its gate again"

    def test_mark_done_refuses_a_step_whose_gate_refused(
        self, build: Any, tmp_path: Path
    ) -> None:
        """An operator cannot record a refused step done with mark-done."""
        run = _gated(build, tmp_path, {"post_step": ["false"]})
        with pytest.raises(HookFailure):
            drive(run, run.pipe, stub_invoke(), resumed=_resume(run))
        with pytest.raises(Fail, match="post_step"):
            mark_done(run, "s", "S_DONE")

    def test_a_later_passing_gate_lifts_the_refusal(
        self, build: Any, tmp_path: Path
    ) -> None:
        """The refusal record is removed once a post_step gate passes."""
        run = _gated(build, tmp_path, {"post_step": ["false"]})
        with pytest.raises(HookFailure):
            drive(run, run.pipe, stub_invoke(), resumed=_resume(run))
        assert (run.run_dir / GATE_FILENAME).exists()

        run.hooks = resolve_hooks({}, tmp_path / "absent.toml")
        outcome = drive(run, run.pipe, stub_invoke(), resumed=_resume(run))
        assert outcome["state"] == "completed"
        assert not (run.run_dir / GATE_FILENAME).exists()
