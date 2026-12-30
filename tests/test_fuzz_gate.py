# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The fuzz gate reaches the router on every host, and fails when it does not.

Source: ``glide/fuzz.py``, ``glide/fuzzgen.py``. The gate used to report
success on a host with no harness CLI: every trial stopped in the planner, and
the planning failure was counted as a step failure, so the router ran never.
Three things are pinned here — the run supplies its own availability lookup, a
run that completed no trial fails, and a planning failure is not a step
failure.

The router is the boundary these tests fake: the gate is what is under test.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any, NoReturn

import pytest

from glide.errors import Fail, HarnessUnavailable
from glide.fuzz import _is_step_failure, run_fuzz
from glide.fuzzgen import HARNESSES, fixture_lookup
from glide.harness.registry import binary_for, is_harness_available

# The harness the fixture's stage files declare, and another CLI the engine
# knows. The fixture's own harness is installed on every host; the other one is
# missing, because the fixture never declares it.
FIXTURE_HARNESS = "opencode:go/fuzz-model@high"
OTHER_HARNESS = "agy:some/model"

# The message the planner writes when no harness binary is on PATH. It is built
# from the real error type, so this test does not copy the wording.
PLANNING_ERROR = str(HarnessUnavailable("s0", [FIXTURE_HARNESS], binary_for))


def fake_router(
    captured: dict[str, Any], outcome: dict[str, Any] | None = None
) -> Callable[..., dict[str, Any]]:
    """Return a router that records what the gate gave it and answers.

    Args:
        captured: The mapping the router records the lookup and the plan in.
        outcome: The result the router returns.

    Returns:
        The router, in the shape ``glide.fuzz`` calls it.
    """

    def drive(
        run: Any,
        pipe: Any,
        invoke: Any,
        resumed: Any = None,
        *,
        lookup: Callable[[str], str | None] | None = None,
    ) -> dict[str, Any]:
        captured["lookup"] = lookup
        # The plan the router would build, from the lookup it was given.
        captured["plan"] = run.ensure_plan(lookup=lookup)
        return outcome or {"state": "completed", "events": []}

    return drive


class TestAvailability:
    """The fuzz run answers the engine's availability check itself."""

    def test_the_run_supplies_a_lookup_that_finds_the_fixture_harness(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The lookup the router receives reports the fixture's harness as installed."""
        captured: dict[str, Any] = {}
        monkeypatch.setattr("glide.fuzz.drive", fake_router(captured))
        run_fuzz(1)
        lookup = captured["lookup"]
        assert lookup is not None
        assert is_harness_available(FIXTURE_HARNESS, lookup)
        assert not is_harness_available(OTHER_HARNESS, lookup)

    def test_the_fixture_lookup_plans_every_step(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The planner finds a harness for every step, so no trial stops there."""
        captured: dict[str, Any] = {}
        monkeypatch.setattr("glide.fuzz.drive", fake_router(captured))
        run_fuzz(1)
        plan = captured["plan"]
        assert plan["steps"]
        for entry in plan["steps"].values():
            assert entry["skipped"] == []

    def test_every_harness_the_fixture_declares_is_found(self) -> None:
        """Each CLI the fixture's own harnesses need is reported as installed."""
        for harness in HARNESSES:
            assert fixture_lookup(binary_for(harness)) is not None


class TestTrialRepository:
    """A trial's run uses the trial's own folder as its repository."""

    def test_the_repository_is_the_trial_folder_not_the_working_directory(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """A trial never reads the caller's checkout, whatever the directory is."""
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()
        monkeypatch.chdir(elsewhere)
        repos: list[Path] = []

        def drive(run: Any, *args: Any, **kwargs: Any) -> dict[str, Any]:
            repos.append(run.repo)
            return {"state": "completed", "events": []}

        monkeypatch.setattr("glide.fuzz.drive", drive)
        run_fuzz(1)
        assert len(repos) == 1
        assert repos[0].name.startswith("glide-fuzz-0-")


class TestGateResult:
    """The gate fails when no trial reached the router."""

    def test_a_run_that_reached_no_router_fails_the_gate(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """A run with no trial reports failure, because it checked nothing."""

        code = run_fuzz(0)
        report = json.loads(capsys.readouterr().out)
        assert code != 0
        assert report["ok"] is False
        assert report["completed"] == 0
        assert report["step_failures"] == 0

    def test_a_step_failure_does_not_fail_the_gate(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """A trial that failed inside the trial still reached the router."""

        def refuse(*args: Any, **kwargs: Any) -> NoReturn:
            raise Fail("step s0: missing expected signal; last line was: junk")

        monkeypatch.setattr("glide.fuzz.drive", refuse)
        code = run_fuzz(3)
        report = json.loads(capsys.readouterr().out)
        assert code == 0
        assert report["ok"] is True
        assert report["completed"] == 0
        assert report["step_failures"] == 3

    def test_a_completed_trial_passes_the_gate(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """A run that completed a trial reports success, with the same keys."""
        captured: dict[str, Any] = {}
        monkeypatch.setattr("glide.fuzz.drive", fake_router(captured))
        code = run_fuzz(3)
        report = json.loads(capsys.readouterr().out)
        assert code == 0
        assert report["ok"] is True
        assert sorted(report) == ["completed", "fuzz_trials", "ok", "step_failures"]


class TestStepFailureRule:
    """A planning failure is not a step failure."""

    def test_a_planning_failure_is_not_a_step_failure(self) -> None:
        """The planner's halt does not read as a step failure."""
        assert not _is_step_failure(PLANNING_ERROR)

    def test_a_missing_signal_is_a_step_failure(self) -> None:
        """A step that produced no declared signal is a step failure."""
        assert _is_step_failure("step s0: missing expected signal; last line was: junk")

    def test_a_missing_artifact_is_a_step_failure(self) -> None:
        """A step that left a required artifact unwritten is a step failure."""
        assert _is_step_failure("step s0: signal received but /run/rd/f.json missing")

    def test_a_planning_failure_stops_the_trial(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A planning failure ends the trial instead of counting a step failure."""

        def planning_failure(*args: Any, **kwargs: Any) -> NoReturn:
            raise HarnessUnavailable("s0", [FIXTURE_HARNESS], binary_for)

        monkeypatch.setattr("glide.fuzz.drive", planning_failure)
        with pytest.raises(HarnessUnavailable):
            run_fuzz(1)
