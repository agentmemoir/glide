# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Recovery: record a finished step that was never signalled, with ``--mark-done``.

Split out of the run application so that module stays under the line limit. The
recovery sequence is unchanged: hold the saved harness map, record the operator's
signal through ``mark_done``, write the outcome, and clear the resume state
unless the run is still blocked or advanced.
"""

from __future__ import annotations

from typing import Any

from glide.cliparse import EXIT_OK, EXIT_TERMINAL, emit, note
from glide.errors import Fail
from glide.markdone import mark_done
from glide.outcomerecord import ADVANCED, write_outcome
from glide.planstore import load_driver_plan, load_plan
from glide.run import Run
from glide.runprep import BLOCKED, clear_resume, guard_finished, write_result


def _hold_saved_map(run: Run) -> None:
    """Load the saved map for ``--mark-done``, holding the last good on a bad read.

    An unreadable map warns once and holds the last good harness — the entry
    the driver last read, else the sidecar snapshot — and never falls back to
    a rotation-derived harness: the ledger must not record a harness nobody
    chose.

    Args:
        run: The run being advanced.
    """
    try:
        saved = load_plan(run.run_dir)
    except Fail as err:
        note(f"plan: {err}; holding the last good harness")
        saved = None
    if saved is not None:
        run.plan = saved
        return
    if run.plan is None:
        run.plan = load_driver_plan(run.run_dir)


def recover(run: Run, args: Any) -> int:
    """Record a finished-but-unsignalled step and advance the run.

    Args:
        run: The run to advance.
        args: The parsed command-line arguments.

    Returns:
        ``0`` when the step advanced or the run completed, else ``1``.

    Raises:
        Fail: The run already finished, or the recovery is refused.
    """
    guard_finished(run, False)  # ``--fresh`` archives nothing on this path
    step_id, signal = args.mark_done
    _hold_saved_map(run)
    outcome = mark_done(run, step_id, signal, force=getattr(args, "force", False))
    state = str(outcome["state"])
    # An advance leaves the run resumable at its target: run.json and resume.json
    # stay as the commit wrote them, and result.json names the next tick.
    if state != ADVANCED:
        # The hooks a live run fires on its terminal state, in the same order.
        if state != BLOCKED:
            run.hook("post_run", state=state)
        if state != "completed":
            run.hook("on_blocked", state=state)
        outcome["hooks"] = run.hook_records()
    # run.json comes last: it stops a later start from correcting result.json.
    write_outcome(run, outcome)
    if state != ADVANCED:
        write_result(run, outcome)
        if state != BLOCKED:
            clear_resume(run)
    emit(outcome)
    # The same rule as a live run: only completed is success. Any other named end
    # (rejected, blocked, exhausted) exits 1 whatever the pipeline lists in ends.
    ok = state == ADVANCED or state == "completed"
    return EXIT_OK if ok else EXIT_TERMINAL


__all__ = ["recover"]
