# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A run's rotation counter never moves backwards inside the run.

Source: `glide/runharness.py` (`select_harness`), `glide/planentry.py`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from steps import one_step
from test_authority import build_run


def test_a_saved_entry_does_not_lower_the_run_counter(
    build: Any, tmp_path: Path
) -> None:
    """A saved entry's next_count (index + 1) never drops the counter the run holds."""
    run = build_run(build, {"s": one_step()}, tmp_path)
    assert run.plan is not None
    run.harness_use["s"] = 5
    run.plan["steps"]["s"]["next_count"] = 1
    _harness, _skipped, _index, next_count = run.select_harness("s")
    assert next_count >= 5
