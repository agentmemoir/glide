# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The stable run-outcome record: ``result.json``.

``run.json`` is the engine's terminal marker for its own resume rules. A caller
that watches a run needs a smaller, stable contract, which also covers the
non-terminal repair pause. This module writes that contract beside the marker,
atomically, so a watcher never has to parse a transcript.

Not every start writes a record: an interrupted run, a declined harness plan and
a dry run write none, for example. ``docs/result-json.md``, section "Which starts
write it", lists the cases.

The record always carries:

* ``state``: ``done``, ``failed``, ``blocked``, or ``repair_pending``.
* ``step``: the step the outcome concerns, when one is known.
* ``next``: where the run goes: the end state for a terminal outcome, the
  step to resume for a blocked run or a repair pause, and ``null`` for an
  engine failure with no router result.
* ``reason``: the completing signal, the blocked line, or the repair error;
  ``null`` when nothing recorded one.
* ``via`` and ``repaired_at``: the completion provenance, when an entry has it.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

from glide.errors import Fail
from glide.jsonio import maybe_record, write_json_atomic
from glide.nesting import parse_json

# The stable outcome record, beside the run's terminal marker.
RESULT_FILENAME = "result.json"

# The engine's success state name, mapped to the stable ``done``.
DONE_SOURCE = "completed"

# The resumable states, which keep their own names.
BLOCKED = "blocked"
REPAIR_PENDING = "repair_pending"

# The state a `--mark-done` recovery reports when it moves the run on.
ADVANCED = "advanced"


def outcome_record(run: Any, outcome: dict[str, Any]) -> dict[str, Any]:
    """Build the stable outcome record for one finished tick.

    Args:
        run: The run that finished the tick.
        outcome: The router result, optionally carrying a ``repair`` mapping.

    Returns:
        The record to write to ``result.json``.
    """
    raw = str(outcome.get("state", "failed"))
    step, reason = _last_transcript(outcome)
    repair = maybe_record(outcome.get("repair"))
    if raw == REPAIR_PENDING and repair is not None:
        if isinstance(repair.get("step"), str):
            step = repair["step"]
        error = repair.get("error")
        reason = (
            str(error)
            if repair.get("status") == "failed" and error
            else "repaired from evidence; advances on the next tick"
        )
    via, repaired_at = _provenance(run, step, repair)
    if raw == ADVANCED:
        # The recovery recorded the step and leaves the next tick to advance, so
        # the record is repair_pending, with the step the run moved to as next.
        return {
            "state": REPAIR_PENDING,
            "step": step,
            "next": _as_str(outcome.get("advanced_to")),
            "reason": reason,
            "via": via,
            "repaired_at": repaired_at,
        }
    # A resumable outcome stays on its step; a terminal outcome names the end it
    # reached.
    if raw in (BLOCKED, REPAIR_PENDING):
        next_step: str | None = step
    else:
        next_step = raw
    return {
        "state": _state_name(raw),
        "step": step,
        "next": next_step,
        "reason": reason,
        "via": via,
        "repaired_at": repaired_at,
    }


def write_outcome(run: Any, outcome: dict[str, Any]) -> None:
    """Write the stable outcome record atomically.

    Args:
        run: The run that finished the tick.
        outcome: The router result.

    Raises:
        Fail: The record could not be written.
    """
    write_json_atomic(Path(run.run_dir) / RESULT_FILENAME, outcome_record(run, outcome))


def write_failed_outcome(run: Any, err: Fail, *, started: bool = False) -> None:
    """Best-effort stable ``failed`` record when the engine itself fails.

    A finished run keeps its record: a command that fails later is not its outcome.
    A resumable run, blocked or repair_pending, keeps its record when the command is
    refused before the engine starts, so a refused command leaves it as it was.

    Args:
        run: The run that failed.
        err: The failure.
        started: Whether the engine had started the run, so the failure is its own.
    """
    from glide.runprep import guard_finished  # runprep reaches this module

    path = Path(run.run_dir) / RESULT_FILENAME
    try:
        guard_finished(run, False)  # raises on a finished run
        if not started and _is_resumable(path):
            return
        write_json_atomic(path, failed_record(str(err)))
    except Exception:  # noqa: BLE001 - a failure record must not mask the error
        return


def failed_record(reason: str) -> dict[str, Any]:
    """Build a stable record for an engine failure with no router result.

    Args:
        reason: The failure text.

    Returns:
        The record to write to ``result.json``.
    """
    return {
        "state": "failed",
        "step": None,
        "next": None,
        "reason": reason,
        "via": None,
        "repaired_at": None,
    }


def _is_resumable(path: Path) -> bool:
    """Return whether the record at ``path`` names a state the run resumes from.

    A missing or unreadable record is not resumable, so a failure may replace it.
    """
    try:
        record = maybe_record(parse_json(path.read_text()))
    except (OSError, ValueError):
        return False
    return record is not None and record.get("state") in (BLOCKED, REPAIR_PENDING)


def _state_name(raw: str) -> str:
    """Map the engine's state name to the stable contract name."""
    if raw == DONE_SOURCE:
        return "done"
    if raw in (BLOCKED, REPAIR_PENDING):
        return raw
    return "failed"


def _last_transcript(
    outcome: dict[str, Any],
) -> tuple[str | None, str | None]:
    """Return the last transcript row's step and signal, when present."""
    transcript = outcome.get("transcript")
    if not isinstance(transcript, list) or not transcript:
        return None, None
    rows = cast("list[object]", transcript)
    row = maybe_record(rows[-1])
    if row is None:
        return None, None
    step = row.get("step")
    signal = row.get("signal")
    return (
        step if isinstance(step, str) else None,
        signal if isinstance(signal, str) else None,
    )


def _provenance(
    run: Any, step: str | None, repair: dict[str, Any] | None
) -> tuple[str | None, str | None]:
    """Return the completion provenance for a step, or the repair's own."""
    if repair is not None:
        return "auto-repair", _as_str(repair.get("attempted_at"))
    if step is None:
        return None, None
    try:
        from glide.authority import load_ledger

        ledger = load_ledger(Path(run.run_dir))
    except Exception:  # noqa: BLE001 - provenance must never fail a record
        return None, None
    if ledger is None:
        return None, None
    entry = maybe_record(ledger.get("steps", {}).get(step))
    if entry is None:
        return None, None
    return _as_str(entry.get("via")), _as_str(entry.get("repaired_at"))


def _as_str(value: object) -> str | None:
    """Return ``value`` when it is a string, else ``None``."""
    return value if isinstance(value, str) else None


__all__ = [
    "BLOCKED",
    "DONE_SOURCE",
    "REPAIR_PENDING",
    "RESULT_FILENAME",
    "failed_record",
    "outcome_record",
    "write_outcome",
]
