# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Where a run lives: its run directory, which must sit inside the repository.

The run directory is formatted from pipeline and input values. With ``--fresh``
every entry in it is moved aside, so a directory that is the repository itself,
or lies outside it, is refused before anything is created or moved.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from glide.errors import Fail
from glide.pipeline import Pipeline


def resolve_run_dir(pipe: Pipeline, repo: Path, inputs: dict[str, Any]) -> Path:
    """Resolve the run directory, which must lie strictly inside the repository.

    Args:
        pipe: The validated pipeline, whose ``run_dir`` template is formatted.
        repo: The repository root.
        inputs: The resolved input values.

    Returns:
        The resolved run directory.

    Raises:
        Fail: The template resolves to the repository itself or outside it.
    """
    run_dir = (repo / pipe.format_run_dir(inputs)).resolve()
    if run_dir == repo or not run_dir.is_relative_to(repo):
        raise Fail(
            f"run_dir {pipe.run_dir!r} must resolve inside the repository, not {run_dir}"
        )
    return run_dir
