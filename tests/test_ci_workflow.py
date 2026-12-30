# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The CI workflow tests every Python version and ends in one gate job.

Source: `.github/workflows/ci.yml`, `docs/install.md`, `CHANGELOG.md`.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any, cast

import pytest
import yaml

CI_WORKFLOW = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "ci.yml"


def _document() -> dict[Any, Any]:
    """Return the decoded workflow."""
    return cast("dict[Any, Any]", yaml.safe_load(CI_WORKFLOW.read_text()))


def _steps(job: str) -> list[dict[str, Any]]:
    """Return one job's steps."""
    return cast("list[dict[str, Any]]", _document()["jobs"][job]["steps"])


def test_every_matrix_version_runs_the_test_suite() -> None:
    """The verify job, which runs on 3.11 to 3.15, runs `uv run pytest -q`."""
    commands = [str(step.get("run", "")).strip() for step in _steps("verify")]
    assert "uv run pytest -q" in commands


def test_the_gate_waits_for_every_other_job() -> None:
    """A job added later must join the gate, and the gate always reports."""
    jobs = _document()["jobs"]
    assert set(jobs["pr-ok"]["needs"]) == set(jobs) - {"pr-ok"}
    assert jobs["pr-ok"]["if"] == "always()"
    assert jobs["pr-ok"]["name"] == "pr-ok"


def test_no_filter_can_skip_the_gate_on_a_pull_request() -> None:
    """A path or branch filter would leave a required check pending forever.

    YAML 1.1 reads the workflow's ``on`` key as the boolean true.
    """
    triggers = _document()[True]
    assert "pull_request" in triggers
    assert triggers["pull_request"] is None


@pytest.mark.parametrize(
    ("results", "passes"),
    [
        ("success success success", True),
        ("success failure success", False),
        ("success success cancelled", False),
        ("skipped success success", False),
    ],
)
def test_the_gate_passes_only_when_every_job_succeeded(
    results: str, passes: bool
) -> None:
    """The gate's own script decides, run the way the runner starts it."""
    (step,) = _steps("pr-ok")
    assert step["env"] == {"RESULTS": "${{ join(needs.*.result, ' ') }}"}
    done = subprocess.run(
        ["bash", "-e", "-c", step["run"]],
        env={**os.environ, "RESULTS": results},
        capture_output=True,
        timeout=30,
        check=False,
    )
    assert (done.returncode == 0) is passes


def test_the_temp_root_check_reads_the_whole_listing() -> None:
    """The listing is not piped into a reader that can exit before it ends.

    The runner's shell sets ``pipefail``, so ``grep -q`` closing the pipe early
    turned a populated temp root into a failed job.
    """
    script = "\n".join(str(step.get("run", "")) for step in _steps("noexec"))
    assert "/mnt/noexec/pytest" in script
    assert "| grep -q" not in script


def test_every_checkout_leaves_no_credentials_behind() -> None:
    """A checkout that keeps its token leaves it in the clone for later steps.

    Every workflow is checked, so a checkout in a job added later is covered too.
    """
    for path in sorted(CI_WORKFLOW.parent.glob("*.yml")):
        document = cast("dict[Any, Any]", yaml.safe_load(path.read_text()))
        for job in document["jobs"].values():
            for step in job.get("steps", []):
                if str(step.get("uses", "")).startswith("actions/checkout@"):
                    kept = step.get("with", {}).get("persist-credentials")
                    assert kept is False, f"{path.name}: {step['uses']}"
