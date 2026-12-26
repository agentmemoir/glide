# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The resume assessment tells an end state from an unknown step.

Source: ``glide/runprep.py``. Regression test for glide issue #243.
"""

from __future__ import annotations

import json
from argparse import Namespace
from pathlib import Path
from typing import Any

import pytest

from builders import resume_of, stub_invoke
from glide.router import drive
from glide.runprep import assess, load_resume
from steps import edge_step
from test_authority import build_run


def test_a_resume_at_an_end_state_is_reported_as_ended(
    build: Any, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An edge into an end state leaves a valid snapshot that names it."""
    steps = {"s": edge_step(S_DONE="blocked")}
    run = build_run(build, steps, tmp_path, ends=["blocked"])
    drive(run, run.pipe, stub_invoke({"s": "S_DONE"}))
    assert resume_of(run.run_dir)["current"] == "blocked"
    capsys.readouterr()

    load_resume(run, Namespace(resume=True))

    lines = capsys.readouterr().err.splitlines()
    report = json.loads(next(line for line in lines if "resuming" in line))
    assert report["verdict"] == "ended (at an end state; no step left to run)"


def test_an_unknown_step_is_still_reported_as_corrupt(
    build: Any, tmp_path: Path
) -> None:
    """A name that is neither a step nor an end state resolves nowhere."""
    run = build_run(build, {"s": edge_step(S_DONE="completed")}, tmp_path)

    assert assess(run, "gone")["verdict"].startswith("corrupt")
