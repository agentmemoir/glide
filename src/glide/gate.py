# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The record of a refused post_step gate.

A post_step gate runs after a step's signal is decided and before the step is
committed. When the gate refuses, the step has no completion record, but its
signal and required artifact stay on disk. A later attempt would then find that
evidence and record the step done without running the gate again. This record
blocks that: it names the step whose gate refused, and it stays until a
post_step gate passes. While it names a step, that step cannot be completed by
auto-repair or by mark-done; it runs again and the gate runs again.
"""

from __future__ import annotations

import contextlib
import time
from pathlib import Path
from typing import Any

from glide.errors import Fail, HookFailure
from glide.jsonio import maybe_record, read_json, write_json_atomic

# The refused-gate record, beside the resume state.
GATE_FILENAME = "gate.json"


def _path(run: Any) -> Path:
    """Return the refused-gate record's path for a run."""
    return Path(run.run_dir) / GATE_FILENAME


def record_refusal(run: Any, step_id: str, err: HookFailure) -> None:
    """Record that the post_step gate refused a step.

    Args:
        run: The run being driven.
        step_id: The step whose gate refused.
        err: The refusal, with its exit status and reason.
    """
    write_json_atomic(
        _path(run),
        {
            "point": "post_step",
            "step": step_id,
            "exit_code": err.exit_code,
            "reason": str(err),
            "refused_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        },
    )


def clear_refusal(run: Any) -> None:
    """Remove the refused-gate record once a post_step gate has passed.

    Args:
        run: The run being driven.
    """
    with contextlib.suppress(OSError):
        _path(run).unlink(missing_ok=True)


def refused(run: Any, step_id: str) -> bool:
    """Return whether the post_step gate refused this step and has not passed since.

    An unreadable record is treated as a refusal of the step: the gate's answer
    is not known, so the step is not completed from evidence.

    Args:
        run: The run being driven.
        step_id: The step to check.

    Returns:
        ``True`` when the record names this step, or cannot be read.
    """
    path = _path(run)
    if not path.exists():
        return False
    try:
        record = maybe_record(read_json(path))
    except Fail:
        return True
    return record is None or record.get("step") == step_id


def require_not_refused(run: Any, step_id: str) -> None:
    """Refuse to complete a step whose post_step gate refused and has not passed.

    Args:
        run: The run being driven.
        step_id: The step about to be recorded done.

    Raises:
        Fail: The gate refused this step, so it must run again first.
    """
    if refused(run, step_id):
        raise Fail(
            f"the post_step gate refused step {step_id!r} and has not passed since; "
            "the step must run again so the gate can pass"
        )


__all__ = [
    "GATE_FILENAME",
    "clear_refusal",
    "record_refusal",
    "refused",
    "require_not_refused",
]
