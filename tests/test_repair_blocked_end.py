# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A repaired completion that ends blocked stays resumable.

Source: ``glide/recovery.py`` and ``glide/runner_app.py``. Regression tests for glide
issues #233 and #260.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from builders import resume_of, stub_invoke
from glide.cliparse import EXIT_TERMINAL
from glide.runner_app import execute
from steps import edge_step, one_step
from test_repair_bounded import _crashed_after_signal, _stub_cli
from test_repair_cli import _args

# A step at its round cap: the repair routes it to ``on_exhausted``.
EXHAUSTED = {**edge_step(S_DONE="s"), "on_exhausted": "blocked"}


@pytest.mark.parametrize(
    "step",
    [one_step(end="blocked"), edge_step(S_DONE="blocked"), EXHAUSTED],
    ids=["end", "edge", "on_exhausted"],
)
def test_a_plain_resume_after_a_repaired_blocked_end_runs_the_step_again(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, step: dict[str, Any]
) -> None:
    """The repair reports the blocked end once, then the step is launched."""
    run = _crashed_after_signal(
        build,
        tmp_path,
        step,
        ends=["completed", "blocked"],
        extra="default_rounds: 1\n",
    )
    _stub_cli(run, monkeypatch)
    result = run.run_dir / "result.json"

    assert execute(run, _args()) == 0
    assert execute(run, _args()) == EXIT_TERMINAL
    assert json.loads(result.read_text())["state"] == "blocked"
    assert resume_of(run.run_dir)["current"] == "s"
    ran: list[str] = []
    stub = stub_invoke()

    def invoke(*args: Any, **kwargs: Any) -> Any:
        """Note the step, then answer as the stub does."""
        ran.append(str(kwargs.get("sid")))
        return stub(*args, **kwargs)

    monkeypatch.setattr("glide.invoke.invoke", invoke)

    assert execute(run, _args()) == EXIT_TERMINAL
    assert ran == ["s"]
