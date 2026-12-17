# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Tests for inputs that must not reach outside the run directory or crash a run.

Sources: ``glide/recovery.py``, ``glide/ledger.py``, ``glide/pipeline.py``,
``glide/stage.py``, and ``glide/cli.py``. Audit findings C1, I1, I15, and I16.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from builders import write_stage
from glide.cli import main
from glide.errors import Fail
from glide.ledger import artifact_is_empty, snapshot_before
from glide.pipeline import validate
from glide.recovery import _clean_step_scratch
from glide.stage import load_stage
from steps import minimal_pipeline, one_step

EXIT_CONFIG = 2


def _run(run_dir: Path, steps: dict[str, Any]) -> SimpleNamespace:
    """Build the fields of a run that the path helpers read."""
    return SimpleNamespace(
        run_dir=run_dir, steps=steps, outputs={}, visits={}, reframe=True
    )


@pytest.fixture
def run_dir(tmp_path: Path) -> Path:
    """Return an empty run directory inside the per-test temp directory."""
    path = tmp_path / "run"
    path.mkdir()
    return path


class TestRunPathsStayInsideRunDir:
    """A run-relative path in a step definition never names a file outside it."""

    def test_scratch_reset_keeps_an_absolute_file_outside(
        self, run_dir: Path, tmp_path: Path
    ) -> None:
        """A changed task input must not delete a file outside the run directory."""
        victim = tmp_path / "victim.txt"
        victim.write_text("keep me")
        run = _run(run_dir, {"s": {"require_file": str(victim)}})
        with pytest.raises(Fail, match="escapes the run directory"):
            _clean_step_scratch(run, {"steps": {}}, "s")
        assert victim.read_text() == "keep me"

    def test_scratch_reset_refuses_a_dotdot_path(
        self, run_dir: Path, tmp_path: Path
    ) -> None:
        """A relative path that climbs out of the run directory is refused."""
        victim = tmp_path / "victim.txt"
        victim.write_text("keep me")
        run = _run(run_dir, {"s": {"require_file": "../victim.txt"}})
        with pytest.raises(Fail, match="escapes the run directory"):
            _clean_step_scratch(run, {"steps": {}}, "s")
        assert victim.read_text() == "keep me"

    def test_snapshot_refuses_a_source_outside_the_run_dir(
        self, run_dir: Path, tmp_path: Path
    ) -> None:
        """A snapshot must not copy an outside file into the run directory."""
        outside = tmp_path / "outside.txt"
        outside.write_text("outside data")
        step = {"snapshot": {"from": str(outside), "to": "snap.txt"}}
        run = _run(run_dir, {"s": step})
        with pytest.raises(Fail, match="escapes the run directory"):
            snapshot_before(run, "s")
        assert not (run_dir / "snap.txt").exists()

    def test_snapshot_refuses_a_target_outside_the_run_dir(
        self, run_dir: Path, tmp_path: Path
    ) -> None:
        """A snapshot must not write a copy to a path outside the run directory."""
        (run_dir / "draft.txt").write_text("draft")
        target = tmp_path / "outside.txt"
        step = {"snapshot": {"from": "draft.txt", "to": str(target)}}
        run = _run(run_dir, {"s": step})
        with pytest.raises(Fail, match="escapes the run directory"):
            snapshot_before(run, "s")
        assert not target.exists()


class TestStepIdsArePlainNames:
    """A step id becomes a file name, so it cannot carry path characters."""

    @pytest.mark.parametrize(
        "sid", ["../escape", "/opt/evil", "nested/step", "..", ".", ".hidden", "a\\b"]
    )
    def test_path_characters_in_a_step_id_are_refused(
        self, sid: str, tmp_path: Path
    ) -> None:
        """validate() refuses the step id before it writes any run file."""
        write_stage(tmp_path / "stages", "s.md", placeholders=["X"])
        raw = minimal_pipeline(start=sid)
        raw["steps"] = {sid: raw["steps"]["s"]}
        with pytest.raises(Fail, match="step id"):
            validate(raw, tmp_path)


class TestMalformedInputsFailClosed:
    """A bad file or template is a config error, not a traceback."""

    def test_non_utf8_stage_file_is_a_fail(self, tmp_path: Path) -> None:
        """Undecodable bytes in a stage file raise Fail, not UnicodeDecodeError."""
        stage = tmp_path / "s.md"
        stage.write_bytes(b"---\nharness: x\n---\n\xff\xfe body\n")
        with pytest.raises(Fail):
            load_stage(stage)

    def test_unparseable_stage_frontmatter_is_a_fail(self, tmp_path: Path) -> None:
        """Malformed YAML in the frontmatter raises Fail, not a YAML error."""
        stage = tmp_path / "s.md"
        stage.write_text("---\n: bad\n  - [\n---\nbody\n")
        with pytest.raises(Fail):
            load_stage(stage)

    @pytest.mark.parametrize("template", ["runs/{missing}", "runs/{0}", "runs/{"])
    def test_run_dir_template_that_cannot_format_is_a_config_error(
        self, build: Any, template: str, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """A run_dir template that cannot be formatted exits with the config code."""
        path = build({"s": one_step()}, run_dir=template)
        argv = ["run", "--pipeline", str(path), "--input", "run_number=1"]
        assert main(argv) == EXIT_CONFIG


class TestUndecodableArtifact:
    """Model output that is not UTF-8 never stops the artifact gate."""

    def test_non_utf8_artifact_is_read_with_replacement(self, tmp_path: Path) -> None:
        """Undecodable bytes count as content, so the artifact is not empty."""
        artifact = tmp_path / "findings.json"
        artifact.write_bytes(b"\xff\xfe not json")
        assert artifact_is_empty(artifact) is False
