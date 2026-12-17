# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A harness that writes no log or cannot start is a failure, not a traceback.

Source: `glide/runlog.py` (`read_log`), `glide/attach.py` (`run_plain`).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from glide.attach import run_plain
from glide.errors import Fail
from glide.runlog import read_log


def test_missing_run_log_is_a_failure(tmp_path: Path) -> None:
    """A child that exits without writing its run log fails the step."""
    with pytest.raises(Fail):
        read_log(tmp_path / "s-task-r1.log")


def test_harness_that_cannot_start_is_a_failure(tmp_path: Path) -> None:
    """A non-executable harness fails the step instead of raising PermissionError."""
    harness = tmp_path / "harness"
    harness.write_text("#!/bin/sh\nexit 0\n")
    harness.chmod(0o644)

    with pytest.raises(Fail):
        run_plain([str(harness)], tmp_path / "s-task-r1.log", None, None, None, None)
