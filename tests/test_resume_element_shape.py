# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Every element of a resume snapshot has the type the engine writes.

Source: `glide/recovery.py` (`check_resume_shape`).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from glide.errors import Fail
from glide.recovery import check_resume_shape
from steps import one_step
from test_authority import build_run

BASE: dict[str, Any] = {"current": "s", "outputs": {}, "visits": {}, "harness_use": {}}


@pytest.mark.parametrize(
    "extra",
    [
        {"events": [1]},
        {"transcript": ["row"]},
        {"outputs": {"s": 123}},
        {"prev_step": []},
        {"visits": {"s": True}},
        {"harness_use": {"s": -1}},
    ],
)
def test_malformed_element_is_refused(
    build: Any, tmp_path: Path, extra: dict[str, Any]
) -> None:
    """A wrong element type is a config failure, not a traceback later."""
    run = build_run(build, {"s": one_step()}, tmp_path)
    with pytest.raises(Fail):
        check_resume_shape(run, {**BASE, **extra}, tmp_path / "resume.json")


def test_well_formed_snapshot_is_accepted(build: Any, tmp_path: Path) -> None:
    """A snapshot in the shape the engine writes passes."""
    run = build_run(build, {"s": one_step()}, tmp_path)
    resumed = {
        **BASE,
        "outputs": {"s": "text"},
        "visits": {"s": 1},
        "harness_use": {"s": 0},
        "events": [{"step": "s"}],
        "transcript": [{"step": "s"}],
        "prev_step": None,
    }
    check_resume_shape(run, resumed, tmp_path / "resume.json")
