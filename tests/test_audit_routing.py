# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Regression tests for routing, resume, and pipeline validation defects.

Each test reproduces one defect through the public entry point and fails on the
code as it was before the fix.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from builders import resume_of, stub_invoke
from glide.errors import Fail
from glide.invoke import _attempt_of
from glide.pipeline import load
from glide.router import drive
from glide.runprep import load_resume, rebase_on_step
from steps import one_step
from test_authority import build_run

Invoked = tuple[str, dict[str, Any]]


def _abc(build: Any, tmp_path: Path, **kwargs: Any) -> Any:
    """Return a run over the chain a -> b -> c, ending at c."""
    steps = {
        "a": {"record_as": "A", "bindings": {"X": "work"}, "when": {"A_DONE": "b"}},
        "b": {"record_as": "B", "bindings": {"X": "work"}, "when": {"B_DONE": "c"}},
        "c": {"record_as": "C", "bindings": {"X": "work"}, "end": "completed"},
    }
    return build_run(build, steps, tmp_path, **kwargs)


class TestDefaultRounds:
    """The pipeline-wide round cap applies to steps that declare no max_rounds."""

    def test_default_rounds_caps_a_loop(
        self, build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A loop with no max_rounds exhausts at the pipeline's default_rounds."""
        # A small guard keeps the unfixed code failing fast instead of spinning
        # through the production guard of 10,000 steps.
        monkeypatch.setattr("glide.router.STEP_GUARD", 50)
        steps = {
            "loop": {
                "record_as": "L",
                "bindings": {"X": "work"},
                "on_exhausted": "rejected",
                "when": {"L_DONE": "loop"},
            }
        }
        run = build_run(
            build,
            steps,
            tmp_path,
            ends=["completed", "rejected"],
            extra="default_rounds: 2\n",
        )
        outcome = drive(run, run.pipe, stub_invoke({"loop": "L_DONE"}))
        assert outcome["state"] == "rejected"
        assert [event["via"] for event in outcome["events"]] == ["edge", "exhausted"]


class TestFromStep:
    """Resuming at a named step with --from-step."""

    def test_from_step_reruns_a_completed_target(
        self, build: Any, tmp_path: Path
    ) -> None:
        """Naming a completed step re-runs it instead of routing past it.

        The rerun routes into c, which already has visits, under the default
        round cap. The rerun visit is not held to that cap (glide issue #132).
        """
        run = _abc(build, tmp_path)
        assert drive(run, run.pipe, stub_invoke({"c": "C_BLOCKED"}))["state"] == (
            "blocked"
        )
        resumed = resume_of(run.run_dir)
        rebase_on_step(run, resumed, "b")

        base = stub_invoke({"b": "B_DONE", "c": "C_DONE"})
        invoked: list[Any] = []

        def invoke(
            harness: str, task_path: Path, log_path: Path, **kwargs: Any
        ) -> Invoked:
            invoked.append(kwargs.get("sid"))
            return base(harness, task_path, log_path, **kwargs)

        outcome = drive(run, run.pipe, invoke, resumed=resumed)
        assert invoked[:1] == ["b"]
        assert outcome["state"] == "completed"

    def test_a_from_step_rerun_is_held_to_the_cap_after_its_visit(
        self, build: Any, tmp_path: Path
    ) -> None:
        """Only the rerun visit is exempt; a later loop visit hits the cap again.

        Source: routedecide.loop_exhausted, "The visit that reruns a step named
        with --from-step is exempt". b blocks, then is rerun. Its first rerun
        visit loops to b and is not capped; its second visit is capped and ends
        at on_exhausted, so b is invoked exactly twice.
        """
        steps = {
            "b": {
                "record_as": "B",
                "bindings": {"X": "work"},
                "on_exhausted": "rejected",
                "when": {"B_DONE": "b"},
            }
        }
        run = build_run(build, steps, tmp_path, ends=["completed", "rejected"])
        assert drive(run, run.pipe, stub_invoke({"b": "B_BLOCKED"}))["state"] == (
            "blocked"
        )
        resumed = resume_of(run.run_dir)
        rebase_on_step(run, resumed, "b")

        base = stub_invoke({"b": "B_DONE"})
        invoked: list[Any] = []

        def invoke(
            harness: str, task_path: Path, log_path: Path, **kwargs: Any
        ) -> Invoked:
            invoked.append(kwargs.get("sid"))
            return base(harness, task_path, log_path, **kwargs)

        outcome = drive(run, run.pipe, invoke, resumed=resumed)
        assert outcome["state"] == "rejected"
        assert invoked == ["b", "b"]

    def test_from_step_refuses_a_ledger_with_unordered_steps(
        self, build: Any, tmp_path: Path
    ) -> None:
        """A ledger entry missing from order is refused, not used as a dominator."""
        run = _abc(build, tmp_path)
        assert drive(run, run.pipe, stub_invoke({"c": "C_BLOCKED"}))["state"] == (
            "blocked"
        )
        doctored: dict[str, Any] = {"order": [], "steps": {"a": {"signal": "A_DONE"}}}
        (run.run_dir / "ledger.json").write_text(json.dumps(doctored))
        args = SimpleNamespace(from_step="b", resume=True, fresh=False)
        with pytest.raises(Fail):
            load_resume(run, args)


class TestResumeFastForward:
    """A resume whose completed step routes onward."""

    def test_next_step_after_fast_forward_is_not_a_resumed_attempt(
        self, build: Any, tmp_path: Path
    ) -> None:
        """The step a fast-forward reaches runs its first attempt, not a resume."""
        run = _abc(build, tmp_path)
        assert drive(run, run.pipe, stub_invoke({"b": "B_BLOCKED"}))["state"] == (
            "blocked"
        )
        # Rewind to a, which already completed and routes to b. b never completed,
        # so its first attempt is not a resumed one.
        snapshot = resume_of(run.run_dir)
        snapshot["current"] = "a"
        snapshot["visits"] = {"a": 1}
        snapshot["outputs"] = {"a": snapshot["outputs"]["a"]}
        snapshot["events"] = snapshot["events"][:1]
        (run.run_dir / "resume.json").write_text(json.dumps(snapshot))

        paths: dict[str, str] = {}
        base = stub_invoke({"b": "B_DONE", "c": "C_DONE"})

        def invoke(
            harness: str, task_path: Path, log_path: Path, **kwargs: Any
        ) -> Invoked:
            if kwargs.get("sid") == "b":
                paths["b"] = task_path.name
            return base(harness, task_path, log_path, **kwargs)

        resumed = resume_of(run.run_dir)
        assert drive(run, run.pipe, invoke, resumed=resumed)["state"] == "completed"
        assert paths["b"] == "b-task-r1.md"


class TestEndStateResume:
    """A resume whose snapshot names an end state."""

    def test_resume_after_an_edge_into_an_end_state(
        self, build: Any, tmp_path: Path
    ) -> None:
        """A run ended by an edge can be resumed when its state was not cleared."""
        steps = {
            "a": {
                "record_as": "A",
                "bindings": {"X": "work"},
                "when": {"A_DONE": "completed"},
            }
        }
        run = build_run(build, steps, tmp_path)
        assert drive(run, run.pipe, stub_invoke())["state"] == "completed"
        assert resume_of(run.run_dir)["current"] == "completed"

        def forbidden(*_: Any, **__: Any) -> Invoked:
            raise AssertionError("a finished run must not invoke a harness")

        outcome = drive(run, run.pipe, forbidden, resumed=resume_of(run.run_dir))
        assert outcome["state"] == "completed"


class TestOnExhaustedTarget:
    """on_exhausted names where a loop ends."""

    def test_on_exhausted_must_name_an_end_state(
        self, build: Any, tmp_path: Path
    ) -> None:
        """A step name is refused: the run would end in an undeclared state."""
        steps = {
            "loop": {
                "record_as": "L",
                "bindings": {"X": "work"},
                "max_rounds": 1,
                "on_exhausted": "next_step",
                "when": {"L_DONE": "loop"},
            },
            "next_step": one_step(),
        }
        with pytest.raises(Fail, match="on_exhausted"):
            load(build(steps))


class TestAttemptFromResumePrompt:
    """The attempt number is read from a resume prompt's name too."""

    @pytest.mark.parametrize(
        ("name", "attempt"),
        [("s-task-r3.md", 3), ("s-resume-r2.md", 2)],
    )
    def test_attempt_number_from_either_prompt(self, name: str, attempt: int) -> None:
        """A resume prompt for attempt 2 is attempt 2, not attempt 1."""
        assert _attempt_of(Path(name)) == attempt
