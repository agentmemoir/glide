# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Tests for the routing loop's decisions.

Source: ``glide/routedecide.py``, ``glide/router.py``, ``glide/dominate.py``, and
``glide/markdone.py``.

Five outcomes, and the order they are checked in is the design: blocked, end,
skip, exhausted, edge. The blocked check comes first on purpose, so a step cannot
route itself out of a blocked state by declaring a matching edge.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from builders import stub_invoke
from conftest import resume_of
from glide.dominate import dominators, successors
from glide.errors import Fail
from glide.pipeline import load
from glide.router import STEP_GUARD, drive
from steps import edge_step, one_step
from test_authority import build_run


def linear_steps() -> dict[str, Any]:
    """Return a two-step mapping: one edge, then one end.

    A step mapping, not a whole pipeline — the builder adds the rest.

    Returns:
        The steps.
    """
    return {
        "a": {"record_as": "A", "bindings": {"X": "work"}, "when": {"A_DONE": "b"}},
        "b": {"record_as": "B", "bindings": {"X": "work"}, "end": "completed"},
    }


class TestEdges:
    """A matched signal routes to its target."""

    def test_an_edge_advances_to_the_next_step(
        self, build: Any, tmp_path: Path
    ) -> None:
        """The normal path through a pipeline."""
        run = build_run(build, linear_steps(), tmp_path)
        outcome = drive(run, run.pipe, stub_invoke({"a": "A_DONE", "b": "B_DONE"}))
        assert outcome["state"] == "completed"
        assert [event["step"] for event in outcome["events"]] == ["a", "b"]

    def test_consecutive_events_chain(self, build: Any, tmp_path: Path) -> None:
        """An event routed by an edge is followed by exactly the step it named.

        Source: the router's core invariant. A router that advanced somewhere else
        would hand the next step context it cannot use.
        """
        run = build_run(build, linear_steps(), tmp_path)
        outcome = drive(run, run.pipe, stub_invoke({"a": "A_DONE", "b": "B_DONE"}))
        events = outcome["events"]
        for before, after in zip(events, events[1:], strict=False):
            if before.get("via") == "edge":
                assert after["step"] == before["routed_to"]

    def test_an_end_step_terminates(self, build: Any, tmp_path: Path) -> None:
        """A step with no routing map ends the run at its declared state."""
        run = build_run(build, {"s": one_step()}, tmp_path)
        assert drive(run, run.pipe, stub_invoke())["state"] == "completed"

    def test_an_edge_into_an_end_state_terminates(
        self, build: Any, tmp_path: Path
    ) -> None:
        """The target may be a state rather than a step."""
        run = build_run(build, {"a": edge_step(A_DONE="completed")}, tmp_path)
        outcome = drive(run, run.pipe, stub_invoke({"a": "A_DONE"}))
        assert outcome["state"] == "completed"
        assert outcome["events"][-1]["routed_to"] == "completed"


class TestBlocked:
    """Any step may end the run as blocked."""

    def test_a_blocked_signal_stops_the_run(self, build: Any, tmp_path: Path) -> None:
        """A blocked head ends the run from any step.

        Source: glide.md, "Any signal whose first token ends in BLOCKED ends the
        run as blocked, from any step."
        """
        run = build_run(build, linear_steps(), tmp_path)
        outcome = drive(run, run.pipe, stub_invoke({"a": "A_BLOCKED: no budget"}))
        assert outcome["state"] == "blocked"

    def test_blocked_never_routes_on_a_matching_edge(
        self, build: Any, tmp_path: Path
    ) -> None:
        """A step must not route itself out of a blocked state it declared.

        Source: routedecide.py, the blocked check runs before the routing map "so a
        step cannot route itself out of a blocked state by declaring a matching
        edge."
        """
        steps = linear_steps()
        steps["a"]["when"]["A_BLOCKED: stuck"] = "b"
        run = build_run(build, steps, tmp_path)
        outcome = drive(run, run.pipe, stub_invoke({"a": "A_BLOCKED: stuck"}))
        assert outcome["state"] == "blocked"
        assert [event["step"] for event in outcome["events"]] == ["a"]

    def test_blocked_is_resumable(self, build: Any, tmp_path: Path) -> None:
        """The operator must be able to fix the blocker and continue.

        Source: router.py, "Blocked is resumable: keep the step's output and visits
        so the operator can fix the blocker and continue. Nothing is consumed."
        """
        run = build_run(build, linear_steps(), tmp_path)
        drive(run, run.pipe, stub_invoke({"a": "A_BLOCKED"}))
        assert resume_of(run.run_dir)["current"] == "a"

    def test_blocked_consumes_no_rotation(self, build: Any, tmp_path: Path) -> None:
        """A blocked attempt must retry the same model next time.

        Source: router.py, "A failed, blocked, or interrupted attempt must retry the
        same harness, or a flaky step would silently change model between
        attempts."
        """
        from glide.rotation import load_rotation

        run = build_run(build, linear_steps(), tmp_path)
        drive(run, run.pipe, stub_invoke({"a": "A_BLOCKED"}))
        assert load_rotation(tmp_path, "rk").get("a", 0) == 0


class TestArtifactGate:
    """The artifact gate runs before routing."""

    def test_a_missing_artifact_fails_the_step(
        self, build: Any, tmp_path: Path
    ) -> None:
        """A signal with no artifact is a failed step, not a routed one.

        Source: routedecide.py, "A signal with no artifact is a failed step, not a
        routed one — except where the step declares ``skip_when_empty``."
        """
        run = build_run(build, {"s": one_step(require_file="out.json")}, tmp_path)
        with pytest.raises(Fail, match="signal received but .* missing"):
            drive(run, run.pipe, stub_invoke())

    def test_an_empty_artifact_skips_when_declared(
        self, build: Any, tmp_path: Path
    ) -> None:
        """ "Nothing to do" is a real answer where the step says so.

        Source: the example pipeline, "An empty one routes straight to finalize
        instead of failing, because 'nothing to find' is a real answer."
        """
        steps = {
            "s": one_step(require_file="f.json", skip_when_empty="done"),
            "done": {"record_as": "D", "bindings": {"X": "x"}, "end": "completed"},
        }
        run = build_run(build, steps, tmp_path)
        (run.run_dir / "f.json").write_text(json.dumps({"findings": []}))
        outcome = drive(run, run.pipe, stub_invoke())
        assert outcome["state"] == "completed"
        assert outcome["events"][0]["via"] == "skip"

    def test_a_populated_artifact_routes_onward(
        self, build: Any, tmp_path: Path
    ) -> None:
        """A non-empty artifact takes the declared edge instead."""
        steps = {
            "s": one_step(require_file="f.json", skip_when_empty="done"),
            "done": {"record_as": "D", "bindings": {"X": "x"}, "end": "completed"},
        }
        run = build_run(build, steps, tmp_path)
        original = stub_invoke()

        def invoke(*args: Any, **kwargs: Any) -> tuple[str, dict[str, Any]]:
            Path(args[2]).parent.joinpath("f.json").write_text(
                '{"findings": [{"id": 1}]}'
            )
            return original(*args, **kwargs)

        outcome = drive(run, run.pipe, invoke)
        assert outcome["state"] == "completed"
        assert outcome["events"][0]["via"] == "end"


class TestLoopExhaustion:
    """A loop cap, and what happens when it is reached."""

    def test_a_loop_rounds_until_the_cap_then_ends(
        self, build: Any, tmp_path: Path
    ) -> None:
        """``max_rounds`` with ``on_exhausted`` is how a loop terminates."""
        steps = {
            "loop": {
                "record_as": "L",
                "bindings": {"X": "work"},
                "max_rounds": 2,
                "on_exhausted": "rejected",
                "when": {"L_DONE": "loop"},
            }
        }
        run = build_run(build, steps, tmp_path, ends=["completed", "rejected"])
        outcome = drive(run, run.pipe, stub_invoke({"loop": "L_DONE"}))
        assert outcome["state"] == "rejected"
        assert outcome["events"][-1]["via"] == "exhausted"

    def test_a_cap_with_no_fallback_is_a_config_error(
        self, build: Any, tmp_path: Path
    ) -> None:
        """Routing onward anyway would silently ignore the cap.

        Source: routedecide.py, "A cap with no fallback is a pipeline bug, and
        routing onward anyway would silently ignore it."
        """
        steps = {
            "loop": {
                "record_as": "L",
                "bindings": {"X": "work"},
                "max_rounds": 2,
                "when": {"L_DONE": "loop"},
            }
        }
        run = build_run(build, steps, tmp_path)
        with pytest.raises(Fail, match="no on_exhausted"):
            drive(run, run.pipe, stub_invoke({"loop": "L_DONE"}))

    def test_a_skip_into_a_capped_step_routes_to_on_exhausted(
        self, build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A skip back into a step at its round cap ends at `on_exhausted`.

        Source: routedecide.py. The skip branch returned before the cap check, so a
        step that skipped to itself ran past `max_rounds` until the step guard.
        """
        steps = {
            "s": {
                "record_as": "S",
                "bindings": {"X": "work"},
                "require_file": "f.json",
                "skip_when_empty": "s",
                "max_rounds": 1,
                "on_exhausted": "rejected",
                "when": {"S_DONE": "s"},
            }
        }
        run = build_run(build, steps, tmp_path, ends=["completed", "rejected"])
        monkeypatch.setattr("glide.router.STEP_GUARD", 5)
        original = stub_invoke({"s": "S_DONE"})
        calls: list[str] = []

        def invoke(*args: Any, **kwargs: Any) -> tuple[str, dict[str, Any]]:
            calls.append("s")
            Path(args[2]).parent.joinpath("f.json").write_text("")
            return original(*args, **kwargs)

        outcome = drive(run, run.pipe, invoke)
        assert outcome["state"] == "rejected"
        assert len(calls) == 1


class TestSnapshots:
    """A step's backup of the artifact it is about to edit."""

    def test_the_snapshot_is_taken_once(self, build: Any, tmp_path: Path) -> None:
        """The second round must compare against what the *first* reviser saw.

        Source: ledger.py, "The target is never overwritten, so the second round of
        a loop compares against what the *first* reviser received rather than
        against its own predecessor's edits."
        """
        steps = {
            "s": {
                "record_as": "S",
                "bindings": {"X": "work"},
                "snapshot": {"from": "f.json", "to": "f.before.json"},
                "end": "completed",
            }
        }
        run = build_run(build, steps, tmp_path)
        (run.run_dir / "f.json").write_text("original")
        drive(run, run.pipe, stub_invoke())
        (run.run_dir / "f.json").write_text("edited")
        from glide.ledger import snapshot_before

        snapshot_before(run, "s")
        assert (run.run_dir / "f.before.json").read_text() == "original"


class TestDominators:
    """What every path to a step must pass through."""

    def _pipe(self, build: Any, steps: dict[str, Any], start: str = "a") -> Any:
        """Return a validated pipeline for a steps mapping.

        Real stage files are written, because dominators are a property of the
        *validated* graph: a pipeline that does not validate has no graph to reason
        about.

        Args:
            build: The pipeline-builder fixture.
            steps: The step mapping.
            start: The start step.

        Returns:
            The validated pipeline.
        """
        return load(build(steps, start=start, ends=["completed", "rejected"]))

    def test_a_linear_pipeline_dominates_from_the_front(self, build: Any) -> None:
        """Everything before a step dominates it."""
        pipe = self._pipe(build, linear_steps())
        assert dominators(pipe)["b"] == {"a", "b"}

    def test_a_start_step_dominates_only_itself(self, build: Any) -> None:
        """Nothing precedes the start, so it needs no proof."""
        assert dominators(self._pipe(build, linear_steps()))["a"] == {"a"}

    def test_a_diamond_dominates_only_the_join(self, build: Any) -> None:
        """The join's two branches do *not* dominate it: a run may take either.

        Source: dominate.py, "A step with a ``skip_when_empty`` edge still dominates
        nothing extra, because a run may legitimately bypass it."
        """
        pipe = self._pipe(
            build,
            {
                "a": edge_step(A_DONE="b", A_SKIP="c"),
                "b": edge_step(B_DONE="d"),
                "c": edge_step(C_DONE="d"),
                "d": {"record_as": "D", "bindings": {"X": "x"}, "end": "completed"},
            },
        )
        assert dominators(pipe)["d"] == {"a", "d"}

    def test_terminal_states_are_not_successors(self) -> None:
        """A state has no steps after it, so it cannot be a graph node."""
        out = successors({"a": edge_step(A_DONE="completed")})
        assert out == {"a": set()}


class TestMissingSignal:
    """A step that never signalled."""

    def test_a_missing_signal_fails_the_step(self, build: Any, tmp_path: Path) -> None:
        """Chat text alone never counts, and neither does an unsignalled run.

        Source: the engine's core contract, and the reason auto-exit exists at all.
        """
        run = build_run(build, {"s": one_step()}, tmp_path)
        with pytest.raises(Fail, match="missing expected signal"):
            drive(run, run.pipe, stub_invoke(missing_signal_steps=["s"]))

    def test_the_error_names_the_last_line(self, build: Any, tmp_path: Path) -> None:
        """The operator needs to see what the agent actually wrote."""
        run = build_run(build, {"s": one_step()}, tmp_path)
        with pytest.raises(Fail, match="worked, but never signalled"):
            drive(run, run.pipe, stub_invoke(missing_signal_steps=["s"]))

    def test_the_step_guard_is_finite(self) -> None:
        """A cycle with no cap is a pipeline bug and must not spin forever.

        Source: router.py, "A cycle with no round cap is a pipeline bug, and an
        unbounded loop would spin forever consuming a model budget."
        """
        assert STEP_GUARD == 10_000
