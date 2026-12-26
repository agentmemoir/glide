# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Proving that a step completed, and recording one completion."""

from __future__ import annotations

from typing import Any, cast

from glide.authority import output_matches
from glide.errors import Fail


def already_completed(
    run: Any,
    step_id: str,
    visits: int | None = None,
    task_sha256: str | None = None,
) -> dict[str, Any] | None:
    """Return a step's entry when its output already proves it completed.

    Args:
        run: The run being driven.
        step_id: The step to check.
        visits: The step's visit count this resume is at. A ledger entry from
            an earlier round proves that round, not this one, so a count
            mismatch leaves the step to run instead of routing to the old
            round's target.
        task_sha256: The invocation hash the snapshot records, if any.

    Returns:
        The ledger entry when it proves completion of *this* round, else
        ``None``. An unprovable entry is treated as "not completed", which is
        the safe direction: the step re-runs rather than advancing on a record
        that cannot be trusted.
    """
    try:
        attempt = run.prove_authority(step_id)
    except Fail:
        return None
    if attempt is None or step_id not in run.outputs:
        return None
    if not output_matches(attempt, run.outputs[step_id]):
        return None
    if not task_sha256 or attempt.get("task_sha256") != task_sha256:
        return None
    recorded = attempt.get("visits")
    if visits is not None and (
        isinstance(recorded, bool)
        or not isinstance(recorded, int)
        or recorded != visits
    ):
        return None
    return cast("dict[str, Any]", attempt)


def _note(run: Any, *args: Any, **kwargs: Any) -> None:
    """Record one completion, forwarding to the ledger.

    Exists so :func:`glide.commit.apply_pending` can be handed a plain callable
    and so this module does not need the ledger's full signature.

    Args:
        run: The run being driven.
        *args: Positional arguments for the ledger's recorder.
        **kwargs: Keyword arguments for the ledger's recorder.
    """
    from glide.ledger import note_completion

    note_completion(run, *args, **kwargs)


__all__ = ["_note", "already_completed"]
