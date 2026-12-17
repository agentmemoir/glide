# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A pipeline run whose task file is missing stops before any step starts.

Source: ``glide/inputs.py``, ``glide/cli.py`` (``build_run``). The defect: a
``task`` input that names no file let the run start, and the error that
eventually followed did not name the file.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from glide.cli import main
from glide.cliparse import EXIT_CONFIG
from steps import one_step


def test_missing_task_file_is_refused_before_a_step_runs(
    build: Any, tmp_path: Path, capsys: Any
) -> None:
    """The config error names TASK.md, and no step writes a prompt or a run directory."""
    pipe = build(
        {"s": one_step()},
        inputs={"task": {"type": "path", "required": True}},
    )
    code = main(
        [
            "run",
            "--pipeline",
            str(pipe),
            "--repo",
            str(tmp_path),
            "--input",
            "task=TASK.md",
            "--dry-run",
        ]
    )
    out = capsys.readouterr().out
    assert code == EXIT_CONFIG
    assert '"config_error"' in out
    assert "TASK.md" in out
    assert not (tmp_path / "run").exists()
