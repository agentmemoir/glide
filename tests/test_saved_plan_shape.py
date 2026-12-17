# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A saved plan entry of the wrong shape stops the run, overlay or not.

Source: ``glide/plan.py`` (``saved_options``). Only an active overlay used to
validate a saved step entry; without one, a non-object entry silently fell
through to a rotation re-decision, which docs/harnesses.md forbids.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from builders import HARNESS_A
from glide.errors import Fail
from glide.plan import plan_harnesses, save_plan
from steps import one_step
from test_authority import build_run


def _lookup(name: str) -> str:
    """Report every stub binary as installed.

    Args:
        name: The binary name.

    Returns:
        A stub path for it.
    """
    return f"/stub/{name}"


@pytest.mark.parametrize("damage", ["broken", None, ["a", "list"]])
def test_a_wrong_shape_saved_entry_stops_without_an_overlay(
    build: Any, tmp_path: Path, damage: Any
) -> None:
    """A saved step that is not an object stops with a fix line, not a re-decision."""
    run = build_run(build, {"s": one_step()}, tmp_path)
    plan, _changed = plan_harnesses(run, lookup=_lookup)
    assert plan["steps"]["s"]["harness"] == HARNESS_A
    plan["steps"]["s"] = damage
    save_plan(run.run_dir, plan)
    with pytest.raises(Fail, match=r"plan: .*saved s must be an object"):
        plan_harnesses(run, lookup=_lookup)
