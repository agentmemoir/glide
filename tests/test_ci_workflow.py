# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The CI verify job runs the test suite on every Python version it declares.

Source: `.github/workflows/ci.yml`, `docs/install.md`, `CHANGELOG.md`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import yaml

CI_WORKFLOW = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "ci.yml"


def _verify_steps() -> list[dict[str, Any]]:
    """Return the steps of the matrix job that runs once per Python version."""
    document = cast("dict[str, Any]", yaml.safe_load(CI_WORKFLOW.read_text()))
    verify = cast("dict[str, Any]", document["jobs"]["verify"])
    return cast("list[dict[str, Any]]", verify["steps"])


def test_every_matrix_version_runs_the_test_suite() -> None:
    """The verify job, which runs on 3.11 to 3.15, runs `uv run pytest -q`."""
    commands = [str(step.get("run", "")).strip() for step in _verify_steps()]
    assert "uv run pytest -q" in commands
