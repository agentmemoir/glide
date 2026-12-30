# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Tests for the per-run harness plan: entries, persistence, and choice.

Source: ``glide/plan.py``, ``glide/planentry.py``, and ``glide/planprompt.py``.

The plan is the run's model map. Every test here pins a rule that exists to
stop a model changing *mid-run*, which is the confusion the whole mechanism is
built to prevent: a retry that switches models makes the run log and the
completion record disagree about who did the work.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from builders import HARNESS_A, HARNESS_B
from glide.errors import Aborted, Fail
from glide.plan import (
    PLAN_VERSION,
    load_plan,
    render_plan,
    save_plan,
)
from glide.planentry import plan_entry, planned_entry
from glide.planprompt import apply_choice, prompt_plan, resolve_answer
from planfix import always, options


class TestPlanEntries:
    """One step's entry: the harness, the skips, and the counter."""

    def test_available_head_is_chosen_with_no_skips(self) -> None:
        """The normal case records nothing to skip."""
        entry = plan_entry("s", options(HARNESS_A, HARNESS_B), 0, always("opencode"))
        assert entry["harness"] == HARNESS_A
        assert entry["skipped"] == []
        assert entry["next_count"] == 1

    def test_a_skip_is_recorded_with_its_missing_binary(self) -> None:
        """The operator needs to know *why* a non-head model is running.

        Source: invoke.py, "an operator watching a stage run a model that is not
        the head of its list needs to know which entries were missing and why."
        """
        entry = plan_entry("s", options(HARNESS_A, HARNESS_B), 0, always("agy"))
        assert entry["harness"] == HARNESS_B
        assert entry["skipped"] == [
            {"harness": HARNESS_A, "missing_binary": "opencode"}
        ]

    def test_the_counter_accounts_for_the_skips(self) -> None:
        """offset + skips + 1, so the next run does not retry a missing head.

        Source: planentry.py, "The accepted invocation persists offset + skips + 1,
        so a later run does not retry a head already known to be missing."
        """
        entry = plan_entry("s", options(HARNESS_A, HARNESS_B), 0, always("agy"))
        assert (entry["index"], entry["next_count"]) == (1, 2)

    def test_nothing_installed_halts(self) -> None:
        """A fail-closed halt, before anything is invoked or written."""
        with pytest.raises(Fail, match="no harness is available"):
            plan_entry("s", options(HARNESS_A, HARNESS_B), 0, always(None))


class TestSavedHarnessAuthority:
    """The saved ``harness`` string is the authority for its step.

    Source: planentry.py, "The saved ``harness`` is the authority. The recorded
    ``index``, ``display``, and counters are evidence for the derivation, never
    gates on the edit."
    """

    def test_a_faithful_record_is_trusted(self) -> None:
        """A resume must not change models."""
        opts = options(HARNESS_A, HARNESS_B)
        recorded = plan_entry("s", opts, 0, always("opencode"))
        assert planned_entry("s", opts, 0, recorded, always("opencode"))["harness"] == (
            HARNESS_A
        )

    def test_a_stale_index_is_ignored(self) -> None:
        """A harness-only edit leaves the old index behind; it is re-derived."""
        opts = options(HARNESS_A, HARNESS_B)
        recorded = plan_entry("s", opts, 0, always("opencode"))
        recorded["harness"] = HARNESS_B
        entry = planned_entry("s", opts, 0, recorded, always("agy"))
        assert (entry["harness"], entry["index"]) == (HARNESS_B, 1)

    def test_a_vanished_binary_stops_with_the_install_fix(self) -> None:
        """The saved choice won, so its missing binary is a stop, not a skip."""
        opts = options(HARNESS_A, HARNESS_B)
        recorded = plan_entry("s", opts, 0, always("opencode"))
        with pytest.raises(Fail, match="install opencode"):
            planned_entry("s", opts, 0, recorded, always("agy"))

    def test_a_dropped_id_stops_instead_of_changing_the_model(self) -> None:
        """A pipeline edit that dropped the id needs a decision, not a guess."""
        recorded = plan_entry("s", options(HARNESS_A, HARNESS_B), 0, always("opencode"))
        with pytest.raises(Fail, match="is not declared for this step"):
            planned_entry(
                "s", options(HARNESS_B), 0, recorded, lambda name: f"/stub/{name}"
            )

    @pytest.mark.parametrize(
        "recorded",
        [
            {"index": True, "harness": HARNESS_A},
            {"index": 0, "next_count": "1", "harness": HARNESS_A},
            {"index": 0, "harness": HARNESS_A, "skipped": "no"},
            {"index": 0, "offset": True, "harness": HARNESS_A},
        ],
    )
    def test_damaged_counters_stop(self, recorded: dict[str, Any]) -> None:
        """A wrongly typed counter field is corruption, not a stale value.

        ``index: True`` is the bool-as-int case: it would be used as ``1`` and
        silently select the second option.
        """
        with pytest.raises(Fail, match="counters are unusable"):
            planned_entry(
                "s", options(HARNESS_A, HARNESS_B), 0, recorded, always("opencode")
            )


class TestPlanPersistence:
    """The plan file, and why a corrupt one stops the run."""

    def test_plan_round_trips(self, tmp_path: Path) -> None:
        """The normal save-then-load path."""
        plan = {"version": PLAN_VERSION, "steps": {"s": {"harness": HARNESS_A}}}
        save_plan(tmp_path, plan)
        assert load_plan(tmp_path) == plan

    def test_absent_plan_is_none(self, tmp_path: Path) -> None:
        """Nothing saved yet is normal."""
        assert load_plan(tmp_path) is None

    def test_in_memory_run_saves_nothing(self) -> None:
        """A caller driving a run directly must not be forced to have a directory."""
        assert load_plan(None) is None
        with pytest.raises(Fail, match="no run directory"):
            save_plan(None, {})

    def test_unparseable_plan_stops_the_run(self, tmp_path: Path) -> None:
        """Replanning would switch a stage's model after part of it already ran.

        Source: plan.py, "A plan that is present but unreadable stops the run
        rather than being silently replaced, because replanning mid-run would
        switch a stage's model after part of that stage has already run."
        """
        (tmp_path / "harnesses.json").write_text("{not json")
        with pytest.raises(Fail, match="does not parse"):
            load_plan(tmp_path)

    def test_wrong_version_stops_the_run(self, tmp_path: Path) -> None:
        """A future entry shape must be refused, not half-understood."""
        (tmp_path / "harnesses.json").write_text(
            json.dumps({"version": PLAN_VERSION + 1, "steps": {}})
        )
        with pytest.raises(Fail, match="expected version 1 and a steps mapping"):
            load_plan(tmp_path)

    def test_render_names_every_skip(self) -> None:
        """An operator reading the plan must see why a non-head model is running."""
        plan = {
            "run_id": "r1",
            "steps": {
                "s": {
                    "harness": HARNESS_B,
                    "display": "B",
                    "skipped": [{"harness": HARNESS_A, "missing_binary": "opencode"}],
                }
            },
        }
        text = render_plan(plan)
        assert "skipped" in text and "opencode not on PATH" in text


class TestOperatorChoice:
    """The interactive choice: what it accepts, and what it refuses."""

    def entry(self) -> dict[str, Any]:
        """Return a fresh plan entry over two installed options.

        Returns:
            The entry.
        """
        return {
            **plan_entry("s", options(HARNESS_A, HARNESS_B), 0, always("opencode")),
            "options": options(HARNESS_A, HARNESS_B),
        }

    def test_the_option_number_is_accepted(self) -> None:
        """The operator can type whichever of the three things they can see."""
        entry = self.entry()
        assert resolve_answer("2", entry) == (1, "")

    def test_the_harness_id_is_accepted(self) -> None:
        """So can the id, for an operator reading the list rather than counting."""
        assert resolve_answer(HARNESS_B, self.entry())[0] == 1

    def test_the_display_name_is_accepted(self) -> None:
        """And the display name, which is what the plan prints first."""
        assert resolve_answer("Display agy:beta/model-two", self.entry())[0] == 1

    def test_an_empty_answer_keeps_the_current_choice(self) -> None:
        """Enter means "no change", not "no answer"."""
        assert resolve_answer("", self.entry())[0] == 0

    def test_q_aborts(self) -> None:
        """No stage may be silently accepted after an abort."""
        assert resolve_answer("q", self.entry()) == (None, "")

    def test_an_unknown_answer_complains_rather_than_guessing(self) -> None:
        """Silently defaulting would pick a model the operator did not choose."""
        index, complaint = resolve_answer("nonsense", self.entry())
        assert index == -1 and "not one of the options" in complaint

    def test_a_missing_binary_is_refused(self) -> None:
        """Choosing something uninstalled would fail later, mid-step."""
        entry = self.entry()
        entry["options"][1]["available"] = False
        index, complaint = resolve_answer("2", entry)
        assert index == 1 and "not on PATH" in complaint

    def test_an_operator_pick_records_no_availability_skip(self) -> None:
        """The choice was made, not forced by a missing binary.

        Source: planprompt.py, "An operator pick advances the rotation past the
        chosen slot and records **no** availability skip: the choice was made, not
        forced by a missing binary. Recording a skip here would make the next run
        step over a slot the operator never refused."
        """
        entry = self.entry()
        entry["skipped"] = [{"harness": HARNESS_A, "missing_binary": "opencode"}]
        apply_choice(entry, 1, "operator")
        assert entry["skipped"] == []
        assert entry["next_count"] == 2

    def test_a_piped_run_is_refused(self, monkeypatch: Any) -> None:
        """A run with no terminal must fail rather than wait for a keystroke.

        Source: planprompt.py, "It needs a terminal. A piped or redirected run is
        refused rather than left waiting for a keystroke that will never come."
        """
        with pytest.raises(Fail, match="needs an interactive terminal"):
            prompt_plan(_fake_run(), {"steps": {}}, lambda h: h, isatty=False)

    def test_a_declined_plan_aborts(self, monkeypatch: Any) -> None:
        """Declining starts nothing and claims nothing."""
        run = _fake_run()
        plan = {"steps": {"s": self.entry()}}
        _answer(monkeypatch, "\nn\n")
        with pytest.raises(Aborted, match="declined"):
            prompt_plan(run, plan, lambda h: h, isatty=True)

    def test_q_aborts_the_whole_choice(self, monkeypatch: Any) -> None:
        """Aborting at one stage must not leave earlier stages accepted."""
        _answer(monkeypatch, "q\n")
        with pytest.raises(Aborted, match="aborted"):
            prompt_plan(
                _fake_run(), {"steps": {"s": self.entry()}}, lambda h: h, isatty=True
            )

    def test_the_header_names_each_step_by_its_record_as(
        self, monkeypatch: Any, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """The step header shows the pipeline's record_as, not a harness name.

        A plan entry never holds record_as, so the header used to fall back to
        the chosen option's display name.
        """
        run = _fake_run()
        run.steps = {"draft": {"record_as": "Drafter"}}
        _answer(monkeypatch, "\nn\n")
        with pytest.raises(Aborted, match="declined"):
            prompt_plan(
                run, {"steps": {"draft": self.entry()}}, lambda h: h, isatty=True
            )
        assert "step draft (Drafter)" in capsys.readouterr().err


def _fake_run() -> Any:
    """Return a run-shaped object for the prompt tests.

    Returns:
        An object with just the attributes the prompt reads.
    """

    class Fake:
        """The minimum the prompt needs."""

        run_dir = Path("/nonexistent")
        steps: dict[str, dict[str, Any]] = {}

    return Fake()


def _answer(monkeypatch: Any, text: str) -> None:
    """Point the prompt at a scripted stdin.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        text: The answers to feed, in order.
    """
    import io
    import sys

    monkeypatch.setattr(sys, "stdin", io.StringIO(text))
