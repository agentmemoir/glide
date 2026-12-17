# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A run directory must resolve inside the repository.

Source: ``glide/cli.py`` (``build_run``). The run directory is formatted from
pipeline and input values; with ``--fresh`` every entry in it is moved aside, so a
run directory that is the repository, or lies outside it, must be refused.
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

import pytest

from glide.cli import build_run as cli_build_run
from steps import one_step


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


@pytest.mark.parametrize("template", [".", "..", "../elsewhere", "runs/../.."])
def test_run_dir_outside_the_repository_is_refused(
    build: Any, capsys: pytest.CaptureFixture[str], template: str
) -> None:
    """The repository root, its parents and siblings are never a run directory."""
    path = build({"s": one_step()}, run_dir=template)
    assert cli_build_run(_args(path)) is None
    assert "run_dir" in capsys.readouterr().out


def test_run_dir_inside_the_repository_is_accepted(build: Any) -> None:
    """A run directory below the repository still builds (control case)."""
    path = build({"s": one_step()}, run_dir="runs/{run_number}")
    run = cli_build_run(_args(path))
    assert run is not None
    assert run.run_dir == (path.parent / "runs" / "1").resolve()
