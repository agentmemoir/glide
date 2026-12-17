# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Proving a resume snapshot against the ledger before a run continues.

Two facts decide the check. A ledger entry names its agent by the display name the
saved harness map gives the harness, so the map is held first. And while a pending
commit waits, the run will hold that commit's outputs, so the ledger is checked
against those rather than against the snapshot. See
:func:`glide.commit.resume_outputs`.
"""

from __future__ import annotations

from typing import Any

from glide.commit import resume_outputs
from glide.ledger import verify_ledger
from glide.planstore import hold_saved_plan


def verify_resume(run: Any, resumed: dict[str, Any]) -> None:
    """Prove every ledger entry against a resume snapshot.

    Args:
        run: The run being continued.
        resumed: The resume snapshot, already shape-checked.

    Raises:
        Fail: The ledger no longer proves a completion the run depends on.
    """
    hold_saved_plan(run)
    verify_ledger(run, resume_outputs(run.run_dir, resumed), resumed.get("current"))


__all__ = ["verify_resume"]
