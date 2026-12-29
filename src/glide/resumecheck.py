# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Proving a resume snapshot against the ledger before a run continues.

Three facts decide the check. A ledger entry names its agent by the display name
the saved harness map gives the harness, so the map is held first. While a pending
commit waits, the run will hold that commit's outputs, so the ledger is checked
against those rather than against the snapshot. See
:func:`glide.commit.resume_outputs`. And the snapshot's visit counts show which
step has started a visit the ledger does not record.
"""

from __future__ import annotations

from typing import Any

from glide.authority import load_ledger
from glide.commit import read_pending, resume_outputs
from glide.jsonio import maybe_record
from glide.ledger import verify_ledger
from glide.planstore import hold_saved_plan
from glide.recovery import already_completed


def verify_resume(run: Any, resumed: dict[str, Any]) -> None:
    """Prove every ledger entry against a resume snapshot.

    Args:
        run: The run being continued.
        resumed: The resume snapshot, already shape-checked. Its ``may_unpin`` names
            the step whose ``require_file`` may differ from its record.

    Raises:
        Fail: The ledger no longer proves a completion the run depends on.
    """
    hold_saved_plan(run)
    # The ledger check reads the visit counts, to know a step's later visit.
    run.visits = dict(resumed.get("visits", {}))
    run.outputs = resume_outputs(run.run_dir, resumed)
    verify_ledger(
        run,
        run.outputs,
        resumed.get("current"),
        may_unpin=resumed.get("may_unpin"),
    )


def end_verdict(run: Any, end: str) -> str:
    """Word the resume assessment of an end state by what the ledger records.

    :func:`verify_resume` has proven every ledger entry by now, so the route is the
    one fact left to read. Recovery stops a resume that has no such entry.

    Args:
        run: The run being continued.
        end: The end state the resume snapshot names.

    Returns:
        ``ended`` only when a ledger entry routes to *end*, else ``unproven``.
    """
    ledger = load_ledger(run.run_dir) or {"steps": {}}
    for entry in ledger["steps"].values():
        if (maybe_record(entry) or {}).get("routed_to") == end:
            return "ended (at an end state; no step left to run)"
    return "unproven (no ledger entry routes to this end state; the resume stops)"


def settled_verdict(run: Any, resumed: dict[str, Any]) -> str | None:
    """Word the resume assessment when the step's own files do not decide it.

    :func:`verify_resume` has set the run's outputs and visit counts by now.

    Args:
        run: The run being continued.
        resumed: The resume snapshot, after ``--from-step`` applied.

    Returns:
        ``pending`` while a crash journal waits, ``complete`` when recovery routes
        past the step, else ``None``.
    """
    if read_pending(run.run_dir) is not None:
        return "pending (a crash journal waits; recovery decides what runs)"
    current = str(resumed["current"])
    if resumed.get("rerun") != current and already_completed(
        run, current, run.visits.get(current), resumed.get("task_sha256")
    ):
        return "complete (the ledger proves this step; the resume does not run it)"
    return None


__all__ = ["end_verdict", "settled_verdict", "verify_resume"]
