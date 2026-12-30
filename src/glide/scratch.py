# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Removing what an abandoned attempt left, before its step runs again."""

from __future__ import annotations

from typing import Any

from glide.authority import pinned_paths
from glide.commit import clear_pending, read_pending
from glide.examine import exists, file_key
from glide.jsonio import maybe_record, require_inside


def visit_record(run: Any) -> dict[str, Any]:
    """Return the resume field that carries the open snapshot visit, if any."""
    visit = run.snapshot_visit
    return {} if visit is None else {"snapshot_visit": visit}


def open_snapshot_visit(run: Any, step_id: str) -> None:
    """Record, at a visit start, which of the step's snapshot files exist.

    The same visit running again keeps its record, because what exists by then may
    be the work of an abandoned attempt.

    Args:
        run: The run about to invoke the step.
        step_id: The step that is starting.
    """
    visit = run.snapshot_visit
    if visit is not None and visit["step"] == step_id:
        return
    snapshot = maybe_record(run.steps[step_id].get("snapshot"))
    if snapshot is None:
        run.snapshot_visit = None
        return
    record: dict[str, Any] = {"step": step_id}
    for key in ("from", "to"):
        label = f"snapshot.{key}"
        record[key] = exists(require_inside(run.run_dir, snapshot[key], label), label)
    run.snapshot_visit = record


def _snapshot_keeps(run: Any, step_id: str) -> set[tuple[int, int] | str]:
    """Return the keys of the snapshot files that a reset must leave in place."""
    snapshot = maybe_record(run.steps.get(step_id, {}).get("snapshot"))
    if snapshot is None:
        return set()
    visit = run.snapshot_visit
    if visit is not None and visit["step"] == step_id:
        keep_from, keep_to = visit["from"], visit["from"] or visit["to"]
    else:  # A resume state written by 0.1.x has no record.
        target = require_inside(run.run_dir, snapshot["to"], "snapshot.to")
        keep_from, keep_to = exists(target, "snapshot.to"), True
    pairs = ((snapshot["from"], keep_from), (snapshot["to"], keep_to))
    return {file_key(run.run_dir, rel) for rel, keep in pairs if keep}


def _clean_step_scratch(run: Any, ledger: dict[str, Any], current: str) -> None:
    """Reset a step to re-run from scratch when its task input hash mismatched.

    Args:
        run: The run being driven.
        ledger: The authoritative ledger record of completions.
        current: The step whose input changed.

    Returns:
        Nothing.
    """
    run.reframe = False
    if current not in ledger.get("steps", {}):
        run.outputs.pop(current, None)
    pending = read_pending(run.run_dir)
    if pending is not None and pending.get("step") == current:
        clear_pending(run.run_dir)
    step = run.steps.get(current, {})
    kept = {file_key(run.run_dir, rel) for rel in pinned_paths(ledger)}
    kept |= _snapshot_keeps(run, current)
    snapshot = maybe_record(step.get("snapshot"))
    for label, rel in (
        ("require_file", step.get("require_file")),
        ("snapshot.to", snapshot.get("to") if snapshot else None),
    ):
        if isinstance(rel, str) and rel:
            path = require_inside(run.run_dir, rel, label)
            if file_key(run.run_dir, rel) not in kept:
                path.unlink(missing_ok=True)


__all__ = ["_clean_step_scratch", "open_snapshot_visit", "visit_record"]
