# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A repaired completion that ends blocked stays resumable.

Source: ``glide/recovery.py``. Regression test for glide issue #233.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from builders import resume_of, stub_invoke
from glide.router import drive
from steps import edge_step, one_step
from test_authority import build_run
from test_repair import _finished, _forbid_harness, _snapshot


@pytest.mark.parametrize(
    "step",
    [one_step(end="blocked"), edge_step(S_DONE="blocked")],
    ids=["end", "edge"],
)
def test_a_plain_resume_after_a_repaired_blocked_end_runs_the_step_again(
    build: Any, tmp_path: Path, step: dict[str, Any]
) -> None:
    """The repair reports the blocked end once, then the step is launched."""
    run = build_run(build, {"s": step}, tmp_path, ends=["completed", "blocked"])
    _finished(run, "s", "S_DONE")
    (run.run_dir / "resume.json").write_text(json.dumps(_snapshot("s")))
    states = [
        drive(run, run.pipe, _forbid_harness, resume_of(run.run_dir))["state"]
        for _ in range(2)
    ]
    assert states == ["repair_pending", "blocked"]
    ran: list[str] = []
    stub = stub_invoke()

    def invoke(*args: Any, **kwargs: Any) -> Any:
        """Note the step, then answer as the stub does."""
        ran.append(str(kwargs.get("sid")))
        return stub(*args, **kwargs)

    drive(run, run.pipe, invoke, resume_of(run.run_dir))

    assert ran == ["s"]
