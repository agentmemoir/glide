# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A harness-only edit in the saved plan is honored, and derived around.

Source: ``glide/planentry.py``, ``derive_saved_entry``. The saved ``harness``
string is the authority: the derivation rebuilds ``index``, ``display``,
``offset``, ``next_count``, and ``skipped`` from it and the stage's options, so
the file does not need a matching edit to any other field. Split from
``test_plan.py`` to keep that file's original persistence and prompt coverage
in one place.
"""

from __future__ import annotations

import pytest

from builders import HARNESS_A, HARNESS_B
from glide import planentry
from glide.planentry import (
    derive_saved_entry,
    plan_entry,
    planned_entry,
    stored_options,
)
from planfix import always, options

# A lookup that finds every stub binary, so availability never gets in the way
# of the rule under test.
FOUND = lambda name: f"/stub/{name}"  # noqa: E731


@pytest.fixture(autouse=True)
def _fresh_warnings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give every test its own once-only warning budget."""
    monkeypatch.setattr(planentry, "_WARNED", set())


class TestHarnessOnlyEdit:
    """A harness-only edit is enough; every other field is derived."""

    def test_every_derived_field_follows_the_saved_harness(self) -> None:
        """The entry is rebuilt around the edited id, like an operator pick."""
        entry = planned_entry(
            "s", options(HARNESS_A, HARNESS_B), 0, {"harness": HARNESS_B}, FOUND
        )
        assert entry["harness"] == HARNESS_B
        assert entry["display"] == f"Display {HARNESS_B}"
        assert (entry["index"], entry["offset"], entry["next_count"]) == (1, 1, 2)
        assert entry["skipped"] == []
        assert entry["options"] == stored_options(options(HARNESS_A, HARNESS_B))
        assert entry["selected_by"] == "saved"

    def test_a_missing_display_comes_from_the_stage_option(self) -> None:
        """A declared id keeps the stage's own display label."""
        recorded = {"harness": HARNESS_A, "index": 9}
        entry = planned_entry("s", options(HARNESS_A, HARNESS_B), 0, recorded, FOUND)
        assert entry["display"] == f"Display {HARNESS_A}"

    def test_a_non_declared_id_keeps_the_saved_display(self) -> None:
        """With no stage or overlay name, the saved display, else the id, wins."""
        entry = derive_saved_entry(
            "s", {"harness": HARNESS_B}, options(HARNESS_A), FOUND
        )
        assert entry is not None
        assert entry["display"] == HARNESS_B
        named = derive_saved_entry(
            "s", {"harness": HARNESS_B, "display": "Mine"}, options(HARNESS_A), FOUND
        )
        assert named is not None
        assert named["display"] == "Mine"

    def test_an_operator_pick_stays_operator(self) -> None:
        """The derivation must not overwrite who chose the harness."""
        recorded = {"harness": HARNESS_B, "selected_by": "operator"}
        entry = planned_entry("s", options(HARNESS_A, HARNESS_B), 0, recorded, FOUND)
        assert entry["selected_by"] == "operator"

    def test_a_non_declared_id_runs_with_one_warning(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """A registry-valid id the stage omits still runs, warned once."""
        first = planned_entry("s", options(HARNESS_A), 0, {"harness": HARNESS_B}, FOUND)
        assert first["harness"] == HARNESS_B
        second = planned_entry(
            "s", options(HARNESS_A), 0, {"harness": HARNESS_B}, FOUND
        )
        assert second["harness"] == HARNESS_B
        err = capsys.readouterr().err
        assert err.count("not declared by the stage") == 1
        assert HARNESS_B in err and "s" in err

    def test_an_overlay_entry_keeps_its_saved_options(self) -> None:
        """The caller's option list, not a re-decision, feeds the derivation."""
        saved = options(HARNESS_A, HARNESS_B)
        recorded = {"harness": HARNESS_B, "index": 0, "options": saved}
        entry = planned_entry("s", saved, 0, recorded, FOUND)
        assert entry["harness"] == HARNESS_B
        assert entry["options"] == stored_options(saved)

    def test_no_harness_recorded_is_not_a_saved_choice(self) -> None:
        """An entry without a harness id has nothing to honor."""
        assert derive_saved_entry("s", {"index": 0}, options(HARNESS_A), FOUND) is None
        assert (
            planned_entry("s", options(HARNESS_A), 0, {"index": 0}, FOUND)["harness"]
            == HARNESS_A
        )


class TestUnknownId:
    """An unknown or invalid saved id warns once and never runs."""

    def test_an_unknown_id_holds_the_last_good_entry(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """The last good harness is kept; the run does not re-decide silently."""
        good = plan_entry("s", options(HARNESS_A, HARNESS_B), 0, always("opencode"))
        recorded = {"harness": "nosuchcli:ghost/model", "index": 0}
        entry = planned_entry(
            "s", options(HARNESS_A, HARNESS_B), 0, recorded, FOUND, hold=good
        )
        assert entry["harness"] == HARNESS_A
        err = capsys.readouterr().err
        assert "not a known harness id" in err and "nosuchcli:ghost/model" in err

    def test_the_warning_fires_once_across_re_reads(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """A later round re-reading the same bad id must not warn again."""
        for _ in range(2):
            planned_entry(
                "s",
                options(HARNESS_A),
                0,
                {"harness": "nosuchcli:ghost/model"},
                FOUND,
            )
        assert capsys.readouterr().err.count("not a known harness id") == 1

    def test_an_unknown_id_without_a_last_good_re_decides(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """With nothing to hold, the step re-decides — loudly, not silently."""
        entry = planned_entry(
            "s", options(HARNESS_A, HARNESS_B), 0, {"harness": "nosuch:x/y"}, FOUND
        )
        assert entry["harness"] == HARNESS_A
        assert "not a known harness id" in capsys.readouterr().err

    def test_an_unknown_effort_warns_and_holds(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """A typo'd effort is the same rule as an unknown id."""
        good = plan_entry("s", options(HARNESS_A), 0, always("opencode"))
        recorded = {"harness": "opencode:alpha/model-one@nonsense"}
        entry = planned_entry("s", options(HARNESS_A), 0, recorded, FOUND, hold=good)
        assert entry["harness"] == HARNESS_A
        assert "not a known harness id" in capsys.readouterr().err
