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

import json
from pathlib import Path
from typing import Any

import pytest

from builders import HARNESS_A, HARNESS_B
from glide import planentry
from glide.errors import Fail
from glide.harness.overlay import Overlay
from glide.plan import (
    PLAN_VERSION,
    load_plan,
    plan_harnesses,
    save_plan,
    saved_harness,
)
from glide.planentry import (
    derive_saved_entry,
    plan_entry,
    planned_entry,
    stored_options,
)
from planfix import always, options
from steps import one_step
from test_authority import build_run


# A lookup that finds every stub binary, so availability never gets in the way
# of the rule under test.
def found(name: str) -> str:
    """Report every stub binary as installed."""
    return f"/stub/{name}"


@pytest.fixture(autouse=True)
def _fresh_warnings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give every test its own once-only warning budget."""
    monkeypatch.setattr(planentry, "_WARNED", set[str]())


class TestHarnessOnlyEdit:
    """A harness-only edit is enough; every other field is derived."""

    def test_every_derived_field_follows_the_saved_harness(self) -> None:
        """The entry is rebuilt around the edited id, like an operator pick."""
        entry = planned_entry(
            "s", options(HARNESS_A, HARNESS_B), 0, {"harness": HARNESS_B}, found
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
        entry = planned_entry("s", options(HARNESS_A, HARNESS_B), 0, recorded, found)
        assert entry["display"] == f"Display {HARNESS_A}"

    def test_a_non_declared_id_keeps_the_saved_display(self) -> None:
        """With no stage or overlay name, the saved display, else the id, wins."""
        entry = derive_saved_entry(
            "s", {"harness": HARNESS_B}, options(HARNESS_A), found
        )
        assert entry is not None
        assert entry["display"] == HARNESS_B
        named = derive_saved_entry(
            "s", {"harness": HARNESS_B, "display": "Mine"}, options(HARNESS_A), found
        )
        assert named is not None
        assert named["display"] == "Mine"

    def test_an_operator_pick_stays_operator(self) -> None:
        """The derivation must not overwrite who chose the harness."""
        recorded = {"harness": HARNESS_B, "selected_by": "operator"}
        entry = planned_entry("s", options(HARNESS_A, HARNESS_B), 0, recorded, found)
        assert entry["selected_by"] == "operator"

    def test_a_non_declared_id_runs_with_one_warning(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """A registry-valid id the stage omits still runs, warned once."""
        first = planned_entry("s", options(HARNESS_A), 0, {"harness": HARNESS_B}, found)
        assert first["harness"] == HARNESS_B
        second = planned_entry(
            "s", options(HARNESS_A), 0, {"harness": HARNESS_B}, found
        )
        assert second["harness"] == HARNESS_B
        err = capsys.readouterr().err
        assert err.count("not declared by the stage") == 1
        assert HARNESS_B in err and "s" in err

    def test_an_overlay_entry_keeps_its_saved_options(self) -> None:
        """The caller's option list, not a re-decision, feeds the derivation."""
        saved = options(HARNESS_A, HARNESS_B)
        recorded = {"harness": HARNESS_B, "index": 0, "options": saved}
        entry = planned_entry("s", saved, 0, recorded, found)
        assert entry["harness"] == HARNESS_B
        assert entry["options"] == stored_options(saved)

    def test_no_harness_recorded_is_not_a_saved_choice(self) -> None:
        """An entry without a harness id has nothing to honor."""
        assert derive_saved_entry("s", {"index": 0}, options(HARNESS_A), found) is None
        assert (
            planned_entry("s", options(HARNESS_A), 0, {"index": 0}, found)["harness"]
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
            "s", options(HARNESS_A, HARNESS_B), 0, recorded, found, hold=good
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
                found,
            )
        assert capsys.readouterr().err.count("not a known harness id") == 1

    def test_an_unknown_id_without_a_last_good_re_decides(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """With nothing to hold, the step re-decides — loudly, not silently."""
        entry = planned_entry(
            "s", options(HARNESS_A, HARNESS_B), 0, {"harness": "nosuch:x/y"}, found
        )
        assert entry["harness"] == HARNESS_A
        assert "not a known harness id" in capsys.readouterr().err

    def test_an_unknown_effort_warns_and_holds(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """A typo'd effort is the same rule as an unknown id."""
        good = plan_entry("s", options(HARNESS_A), 0, always("opencode"))
        recorded = {"harness": "opencode:alpha/model-one@nonsense"}
        entry = planned_entry("s", options(HARNESS_A), 0, recorded, found, hold=good)
        assert entry["harness"] == HARNESS_A
        assert "not a known harness id" in capsys.readouterr().err


class TestSavedPlanReads:
    """A damaged map stops with one exact line; the reads never re-decide."""

    def test_bad_json_stops_with_the_fix_line(self, tmp_path: Path) -> None:
        """The line names the file and the parse error, and nothing else."""
        (tmp_path / "harnesses.json").write_text("{not json")
        with pytest.raises(
            Fail, match=r"plan: fix .*harnesses\.json: .*does not parse"
        ):
            load_plan(tmp_path)

    def test_an_unreadable_file_stops_with_the_fix_line(self, tmp_path: Path) -> None:
        """A directory in the plan file's place is named the same way."""
        (tmp_path / "harnesses.json").mkdir()
        with pytest.raises(Fail, match=r"plan: fix .*harnesses\.json: .*unreadable"):
            load_plan(tmp_path)

    def test_a_partial_editor_write_is_retried(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A read caught mid-edit retries a bounded number of times."""
        plan: dict[str, Any] = {"version": PLAN_VERSION, "steps": {}}
        (tmp_path / "harnesses.json").write_text(json.dumps(plan))
        calls: list[int] = []

        def flaky(path: Path, **_: Any) -> object | None:
            calls.append(1)
            if len(calls) == 1:
                raise Fail("harnesses.json does not parse (caught mid-write)")
            return plan

        from glide import planstore

        monkeypatch.setattr(planstore, "read_json", flaky)
        assert load_plan(tmp_path) == plan
        assert len(calls) == 2

    def test_an_unknown_id_holds_the_sidecar_harness(
        self, build: Any, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """At start-up, the last good harness comes from the driver's snapshot."""
        run = build_run(build, {"s": one_step()}, tmp_path)
        run.overlay = Overlay(stages={"s": [HARNESS_B]})
        plan, _ = plan_harnesses(run, lookup=found)
        save_plan(run.run_dir, plan)
        saved = json.loads((run.run_dir / "harnesses.json").read_text())
        saved["steps"]["s"]["harness"] = "nosuchcli:ghost/model"
        (run.run_dir / "harnesses.json").write_text(json.dumps(saved))
        resumed, _changed = plan_harnesses(run, lookup=found)
        assert resumed["steps"]["s"]["harness"] == HARNESS_B
        err = capsys.readouterr().err
        assert "not a known harness id" in err and "nosuchcli:ghost/model" in err

    def test_an_unknown_unused_option_is_dropped_with_one_warning(
        self, build: Any, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """One typo'd saved option cannot stop a run that does not need it."""
        run = build_run(build, {"s": one_step()}, tmp_path)
        run.overlay = Overlay(stages={"s": [HARNESS_B]})
        plan, _ = plan_harnesses(run, lookup=found)
        plan["steps"]["s"]["options"].append(
            {
                "harness": "nosuchcli:ghost/model",
                "display": "Ghost",
                "binary": "nosuchcli",
                "available": True,
            }
        )
        save_plan(run.run_dir, plan)
        resumed, _changed = plan_harnesses(run, lookup=found)
        kept = [o["harness"] for o in resumed["steps"]["s"]["options"]]
        assert kept == [HARNESS_B]
        err = capsys.readouterr().err
        assert "failed validation" in err and "nosuchcli:ghost/model" in err


class TestOverlayFlag:
    """``harness_overlay`` accepts true and false; anything else stops."""

    def _saved(self, build: Any, tmp_path: Path) -> Any:
        """Return a run with an overlay plan saved, and its saved record."""
        run = build_run(build, {"s": one_step()}, tmp_path)
        run.overlay = Overlay(stages={"s": [HARNESS_B]})
        plan, _ = plan_harnesses(run, lookup=found)
        save_plan(run.run_dir, plan)
        saved = json.loads((run.run_dir / "harnesses.json").read_text())
        return run, saved

    def test_a_false_flag_without_an_overlay_drops_the_marker(
        self, build: Any, tmp_path: Path
    ) -> None:
        """A false saved flag removes the marker only when no overlay is active."""
        run, saved = self._saved(build, tmp_path)
        saved["harness_overlay"] = False
        (run.run_dir / "harnesses.json").write_text(json.dumps(saved))
        run.overlay = None
        resumed, _changed = plan_harnesses(run, lookup=found)
        assert "harness_overlay" not in resumed
        assert resumed["steps"]["s"]["harness"] == HARNESS_B

    def test_an_active_overlay_overrides_a_false_flag(
        self, build: Any, tmp_path: Path
    ) -> None:
        """An active overlay always makes the map an overlay plan."""
        run, saved = self._saved(build, tmp_path)
        saved["harness_overlay"] = False
        (run.run_dir / "harnesses.json").write_text(json.dumps(saved))
        resumed, _changed = plan_harnesses(run, lookup=found)
        assert resumed["harness_overlay"] is True

    def test_a_non_boolean_flag_stops_with_the_fix_line(
        self, build: Any, tmp_path: Path
    ) -> None:
        """A string, number, or null flag is corruption, named with its fix."""
        run, saved = self._saved(build, tmp_path)
        saved["harness_overlay"] = "yes"
        (run.run_dir / "harnesses.json").write_text(json.dumps(saved))
        with pytest.raises(Fail, match="harness_overlay must be true or false"):
            plan_harnesses(run, lookup=found)


def test_the_replan_flag_is_a_documented_choice() -> None:
    """``--replan`` exists as the explicit re-decide path."""
    from glide.cli import build_parser

    args = build_parser().parse_args(
        ["run", "--pipeline", "p", "--repo", "r", "--replan"]
    )
    assert args.replan is True


class TestSavedHarnessHelper:
    """Readers that need only the harness string read the same saved map."""

    def _run_with_plan(self, build: Any, tmp_path: Path, overlay: bool) -> Any:
        """Return a run whose map is saved, with or without an overlay plan."""
        run = build_run(build, {"s": one_step()}, tmp_path)
        if overlay:
            run.overlay = Overlay(stages={"s": [HARNESS_B]})
        plan, _ = plan_harnesses(run, lookup=found)
        save_plan(run.run_dir, plan)
        return run

    @pytest.mark.parametrize("overlay", [True, False], ids=["overlay", "plain"])
    def test_it_reads_the_saved_map_only(
        self, build: Any, tmp_path: Path, overlay: bool
    ) -> None:
        """The saved string is returned as the map holds it."""
        run = self._run_with_plan(build, tmp_path, overlay)
        expected = HARNESS_B if overlay else HARNESS_A
        assert saved_harness(run.run_dir, "s") == expected

    def test_a_stale_index_or_missing_display_changes_nothing(
        self, build: Any, tmp_path: Path
    ) -> None:
        """The helper reads the harness string, not the derived fields."""
        run = self._run_with_plan(build, tmp_path, overlay=False)
        plan_file = run.run_dir / "harnesses.json"
        record = json.loads(plan_file.read_text())
        record["steps"]["s"]["index"] = 9
        record["steps"]["s"].pop("display", None)
        plan_file.write_text(json.dumps(record))
        assert saved_harness(run.run_dir, "s") == HARNESS_A

    def test_a_missing_map_or_step_is_none(self, tmp_path: Path) -> None:
        """Absence is ``None``; only a present-but-unusable map stops."""
        assert saved_harness(tmp_path, "s") is None

    def test_bad_json_stops_with_the_same_line(self, tmp_path: Path) -> None:
        """Every read path fails closed on a damaged map."""
        (tmp_path / "harnesses.json").write_text("{broken")
        with pytest.raises(Fail, match="does not parse"):
            saved_harness(tmp_path, "s")
