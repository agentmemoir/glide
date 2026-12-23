# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Harness-overlay resolution and fail-closed validation contracts."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from builders import HARNESS_A, HARNESS_B
from glide.errors import Fail
from glide.harness.overlay import (
    Overlay,
    load_overlay,
    overlay_candidates,
    overlay_for,
    resolve_overlay,
)
from glide.pipeline import Pipeline
from glide.plan import plan_harnesses, save_plan
from steps import one_step
from test_authority import build_run


def found(name: str) -> str:
    """Report every stub binary as installed."""
    return f"/stub/{name}"


@pytest.mark.parametrize("suffix", [".yaml", ".yml"])
def test_candidates_derive_from_pipeline(tmp_path: Path, suffix: str) -> None:
    assert overlay_candidates(tmp_path / f"flow{suffix}") == [
        tmp_path / ".flow.json",
        tmp_path / ".flow.jsonc",
    ]


def test_resolution_precedence_and_absence(tmp_path: Path) -> None:
    pipeline = tmp_path / "flow.yaml"
    assert resolve_overlay(pipeline) is None
    assert list(tmp_path.iterdir()) == []
    jsonc_path = tmp_path / ".flow.jsonc"
    jsonc_path.write_text("{}")
    assert resolve_overlay(pipeline) == jsonc_path
    json_path = tmp_path / ".flow.json"
    json_path.write_text("{}")
    assert resolve_overlay(pipeline) == json_path
    explicit = tmp_path / "custom.jsonc"
    explicit.write_text("{}")
    assert resolve_overlay(pipeline, explicit) == explicit


@pytest.mark.parametrize("record", [{}, {"stages": {}}, {"names": {}}])
def test_optional_blocks_default_to_empty(tmp_path: Path, record: object) -> None:
    path = tmp_path / "overlay.json"
    path.write_text(json.dumps(record))
    assert load_overlay(path, ["work"]) == Overlay()


def test_load_preserves_stage_order_effort_and_names(tmp_path: Path) -> None:
    path = tmp_path / "overlay.jsonc"
    path.write_text("""{
        // Each named stage replaces its entire list.
        "stages": {"work": ["codex:gpt@high", "claude:sonnet",]},
        "names": {"codex:gpt@high": "Local model"},
    }""")
    assert load_overlay(path, ["work", "review"]) == Overlay(
        stages={"work": ["codex:gpt@high", "claude:sonnet"]},
        names={"codex:gpt@high": "Local model"},
    )


@pytest.mark.parametrize(
    "record, problem",
    [
        ([], "mapping"),
        ({"stage": {}}, "unknown overlay key"),
        ({"stages": []}, "stages.*mapping"),
        ({"stages": None}, "stages.*mapping"),
        ({"stages": {"other": ["codex:gpt"]}}, "unknown stage"),
        ({"stages": {"work": "codex:gpt"}}, "list of names"),
        ({"stages": {"work": []}}, "must not be empty"),
        ({"stages": {"work": [1]}}, "list of names"),
        ({"stages": {"work": ["bad"]}}, "bad harness ref"),
        ({"stages": {"work": ["codex:bad model"]}}, "bad harness ref"),
        ({"stages": {"work": ["unknown:gpt"]}}, "unknown harness cli"),
        ({"stages": {"work": ["codex:gpt@typo"]}}, "unknown effort"),
        ({"names": []}, "names.*mapping"),
        ({"names": None}, "names.*mapping"),
        ({"names": {"codex:gpt": 1}}, "must be a string"),
    ],
)
def test_validation_names_file_and_problem(
    tmp_path: Path, record: object, problem: str
) -> None:
    path = tmp_path / "overlay.json"
    path.write_text(json.dumps(record))
    with pytest.raises(Fail, match=f"overlay.json.*{problem}"):
        load_overlay(path, ["work"])


def test_present_broken_json_does_not_fall_back(tmp_path: Path) -> None:
    (tmp_path / ".flow.json").write_text("/")
    (tmp_path / ".flow.jsonc").write_text("{}")
    pipe = Pipeline(1, "run", {}, "work", ["done"], {}, path=tmp_path / "flow.yaml")
    with pytest.raises(Fail, match=".flow.json.*does not parse"):
        overlay_for(pipe)


def test_missing_explicit_overlay_fails(tmp_path: Path) -> None:
    pipe = Pipeline(1, "run", {}, "work", ["done"], {})
    assert overlay_for(pipe) is None
    with pytest.raises(Fail, match="missing.json.*missing"):
        overlay_for(pipe, tmp_path / "missing.json")


def test_broken_sibling_link_is_not_ignored(tmp_path: Path) -> None:
    path = tmp_path / ".flow.json"
    path.symlink_to(tmp_path / "missing.json")
    assert resolve_overlay(tmp_path / "flow.yaml") == path
    with pytest.raises(Fail, match=".flow.json.*missing"):
        load_overlay(path, [])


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
        # Without the overlay, only a harness of the stage file is declared.
        saved["steps"]["s"]["harness"] = HARNESS_A
        (run.run_dir / "harnesses.json").write_text(json.dumps(saved))
        run.overlay = None
        resumed, _changed = plan_harnesses(run, lookup=found)
        assert "harness_overlay" not in resumed
        assert resumed["steps"]["s"]["harness"] == HARNESS_A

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
