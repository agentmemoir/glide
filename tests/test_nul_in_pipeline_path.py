# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A NUL character in a pipeline path value is a config error that names the key.

Source: ``glide/cli.py`` (``build_run``), ``glide/rundir.py`` (``resolve_run_dir``),
``glide/stepcheck.py`` (``check_paths``) and ``glide/hooks.py`` (``as_argv``). The OS
rejects a NUL character with a ``ValueError`` that names no key, so each value must
stop the command with a config error before the OS sees it.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import pytest

from builders import write_stage
from glide.cli import build_run as cli_build_run

NUL = "\0"


def _pipeline(tmp_path: Path, top: dict[str, Any], step: dict[str, Any]) -> Path:
    """Write a one-step pipeline, with top-level keys replaced and step keys added.

    JSON is valid YAML, and it writes a NUL character as an escape. A YAML
    single-quoted string, which ``repr`` produces, would keep a backslash instead.

    Args:
        tmp_path: The per-test temp directory.
        top: Top-level keys that replace the defaults.
        step: Step keys that are added to the step's defaults.

    Returns:
        The pipeline file path.
    """
    (tmp_path / "stages").mkdir()
    write_stage(tmp_path / "stages", "s.md", name="stage_s", placeholders=["X"])
    doc: dict[str, Any] = {
        "version": 1,
        "run_dir": "runs/{run_number}",
        "inputs": {"run_number": {"type": "int", "required": True}},
        "start": "s",
        "ends": ["completed"],
        "steps": {
            "s": {
                "stage": "stages/s.md",
                "record_as": "S",
                "bindings": {"X": "work"},
                "end": "completed",
                **step,
            }
        },
        **top,
    }
    path = tmp_path / "pipeline.yaml"
    path.write_text(json.dumps(doc))
    return path


def _args(path: Path) -> argparse.Namespace:
    """Return the arguments the run builder reads, with the repository beside the pipeline.

    Args:
        path: The pipeline file.

    Returns:
        The argument namespace.
    """
    return argparse.Namespace(
        pipeline=str(path),
        repo=str(path.parent),
        input=["run_number=1"],
        fresh=False,
    )


CASES = [
    pytest.param(
        {"run_dir": f"runs/a{NUL}b/{{run_number}}"}, {}, "run_dir", id="run_dir"
    ),
    pytest.param({"state_dir": f"state{NUL}dir"}, {}, "state_dir", id="state_dir"),
    pytest.param({}, {"stage": f"stages/s{NUL}.md"}, "step s: stage", id="stage"),
    pytest.param(
        {}, {"require_file": f"out{NUL}.md"}, "step s: require_file", id="require_file"
    ),
    pytest.param(
        {},
        {"snapshot": {"from": f"a{NUL}.md", "to": "c.md"}},
        "step s: snapshot from",
        id="snapshot-from",
    ),
    pytest.param(
        {},
        {"snapshot": {"from": "a.md", "to": f"c{NUL}.md"}},
        "step s: snapshot to",
        id="snapshot-to",
    ),
    pytest.param(
        {"hooks": {"pre_run": [f"scripts/a{NUL}b.sh"]}},
        {},
        "hook pre_run",
        id="hook-program",
    ),
    pytest.param(
        {"hooks": {"pre_run": ["true", f"x{NUL}y"]}},
        {},
        "hook pre_run",
        id="hook-argument",
    ),
]


@pytest.mark.parametrize(("top", "step", "label"), CASES)
def test_nul_in_a_path_value_is_a_config_error(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    top: dict[str, Any],
    step: dict[str, Any],
    label: str,
) -> None:
    """A NUL character in a path value stops the build and names the value."""
    path = _pipeline(tmp_path, top, step)
    assert cli_build_run(_args(path)) is None
    assert f"{label} holds a NUL character" in capsys.readouterr().out


def test_a_pipeline_without_a_nul_character_builds(tmp_path: Path) -> None:
    """The same pipeline without a NUL character still builds a run (control case)."""
    assert cli_build_run(_args(_pipeline(tmp_path, {}, {}))) is not None


def test_a_path_input_with_a_nul_character_names_no_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A path input with a NUL character already ends as 'names no file' (control)."""
    inputs = {
        "run_number": {"type": "int", "required": True},
        "task": {"type": "path", "default": f"a{NUL}b"},
    }
    path = _pipeline(tmp_path, {"inputs": inputs}, {})
    assert cli_build_run(_args(path)) is None
    assert "input 'task' names no file" in capsys.readouterr().out
