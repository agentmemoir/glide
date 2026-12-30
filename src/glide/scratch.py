# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Removing what an abandoned attempt left, before its step runs again."""

from __future__ import annotations

from typing import Any

from glide.authority import pinned_paths
from glide.commit import clear_pending, read_pending
from glide.examine import exists, file_key
from glide.jsonio import maybe_record, require_inside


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
    rel = step.get("require_file")
    if isinstance(rel, str) and rel:
        path = require_inside(run.run_dir, rel, "require_file")
        # A pin proves a completed round. `snapshot.to` is the copy taken before the
        # step edited its input, and nothing can make it again. `snapshot.from` is
        # kept only when that copy exists: without one, the file can be what the
        # abandoned attempt wrote where there was no input.
        snapshot = maybe_record(step.get("snapshot"))
        kept = list(pinned_paths(ledger))
        if snapshot:
            copy = str(snapshot["to"])
            kept.append(copy)
            if exists(require_inside(run.run_dir, copy, "snapshot.to"), "snapshot.to"):
                kept.append(str(snapshot["from"]))
        if file_key(run.run_dir, rel) not in {file_key(run.run_dir, k) for k in kept}:
            path.unlink(missing_ok=True)


__all__ = ["_clean_step_scratch"]
