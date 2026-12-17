# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Recovering a run that was interrupted.

Three paths, in order of preference, and the order is the point: each one is
strictly more trustworthy than the next.

1. **A pending commit.** The previous invocation accepted a signal and wrote its
   intent before all durable files landed. Replaying it is exactly right: the
   harness already did the work, and re-invoking it would double-spend and race
   on the run directory.
2. **A completed ledger entry whose output hash matches.** The completion is
   durable and the advancement is not, so the routing is re-derived from the
   ledger rather than by running the harness again.
3. **The resume snapshot alone.** Trusted as-is, but only after its ledger has
   been re-proven against the current state.

A stale pending commit with no resume state is also replayed, for the same
reason: a previous fresh start crashed mid-commit, and starting over would run
the harness twice.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

from glide.authority import load_ledger, output_matches
from glide.commit import KIND_TERMINAL, apply_pending, clear_pending, read_pending
from glide.errors import Fail
from glide.jsonio import maybe_record, require_inside, sha_file
from glide.ledger import verify_ledger
from glide.repair import (
    REPAIR_FILENAME,
    REPAIR_PENDING,
    clear_marker,
    repair_from_evidence,
    retry_step,
)
from glide.routelog import result, write_resume


def restore(
    run: Any,
    pipe: Any,
    resumed: dict[str, Any] | None,
    transcript: list[dict[str, Any]],
    events: list[dict[str, Any]],
) -> str | dict[str, Any] | None:
    """Restore a previous attempt, replaying a pending commit when one exists.

    Args:
        run: The run being driven.
        pipe: The validated pipeline.
        resumed: The resume snapshot, or ``None`` for a fresh start.
        transcript: The transcript list to fill.
        events: The event list to fill.

    Returns:
        The step to continue at, ``None`` to start at the pipeline's start step, or
        a finished result when recovery completed the run. A result with state
        ``repair_pending`` means the tick wrote a repair and launched nothing.

    Raises:
        Fail: The resume snapshot is corrupt, or the ledger no longer proves.
    """
    if resumed is None:
        run.seed_rotation()
        pending = read_pending(run.run_dir)
        return None if pending is None else replay(run, pending, transcript, events)
    snapshot = maybe_record(resumed)
    if snapshot is None or (
        snapshot.get("current") not in run.steps
        and snapshot.get("current") not in pipe.ends
    ):
        raise Fail("resume.json is corrupt or its step resolves nowhere")
    resumed = snapshot
    run.outputs = dict(resumed.get("outputs", {}))
    run.visits = {str(k): int(v) for k, v in dict(resumed.get("visits", {})).items()}
    run.merge_rotation(resumed)
    run.prev_step = resumed.get("prev_step")
    current = str(resumed["current"])
    transcript[:] = list(resumed.get("transcript", []))
    events[:] = list(resumed.get("events", []))
    if current in pipe.ends:
        # An edge into an end state committed the run as finished, and the resume
        # state was not cleared. A pending commit is replayed first, as usual.
        pending = read_pending(run.run_dir)
        if pending is not None:
            return replay(run, pending, transcript, events)
        verify_ledger(run, run.outputs, None)
        return result(run, current, transcript, events)

    expected_sha = resumed.get("task_sha256")
    if isinstance(expected_sha, str) and expected_sha:
        task_file = resumed.get("task_file")
        mismatch = False
        if not isinstance(task_file, str) or not task_file:
            mismatch = True
        else:
            try:
                candidate = require_inside(
                    run.run_dir, task_file, f"resume task_file for {current!r}"
                )
                if not candidate.is_file():
                    mismatch = True
                else:
                    mismatch = sha_file(candidate) != expected_sha
            except Fail:
                mismatch = True
        if mismatch:
            ledger = load_ledger(run.run_dir) or {}
            _clean_step_scratch(run, ledger, current)
            verify_ledger(run, run.outputs, current)
            return current

    pending = read_pending(run.run_dir)
    if pending is not None:
        return replay(run, pending, transcript, events)

    # A pending or failed repair marker names the step the next tick must retry,
    # even when a crash left the resume state pointing at the routed target.
    retry = retry_step(run)
    if retry is not None and retry in run.steps:
        current = retry

    rerun = resumed.get("rerun") == current
    if rerun:
        run.reframe = False
    completed = (
        None
        if rerun
        else already_completed(run, current, run.visits.get(current), expected_sha)
    )
    if completed is not None:
        clear_marker(run)
        verify_ledger(run, run.outputs, current)
        # The step finished, so whatever it routes to is a fresh attempt.
        run.reframe = False
        routed = completed.get("routed_to")
        if routed in pipe.ends:
            return result(run, str(routed), transcript, events)
        if isinstance(routed, str) and routed in run.steps:
            run.prev_step, current = current, routed
            write_resume(run, current, transcript, events)
            return current
    verify_ledger(run, run.outputs, current)
    if rerun:
        return current
    record = repair_from_evidence(run, current) if expected_sha else None
    if record is not None:
        outcome = result(run, REPAIR_PENDING, transcript, events)
        outcome["repair"] = record
        return outcome
    return current


def _is_count(value: object) -> bool:
    """Return whether a visit or rotation count is a non-negative integer."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def check_resume_shape(run: Any, resumed: dict[str, Any], path: Path) -> None:
    """Refuse a resume snapshot whose fields are not the shape the engine writes.

    Args:
        run: The run being continued.
        resumed: The decoded snapshot.
        path: The resume file, for the message.

    Raises:
        Fail: The current step is unknown, or a field has the wrong shape.
    """
    current = resumed.get("current")
    if not isinstance(current, str) or current not in (*run.steps, *run.pipe.ends):
        raise Fail(f"resume.json names no known step: {path}")
    for key in ("outputs", "visits", "harness_use"):
        if not isinstance(resumed.get(key, {}), dict):
            raise Fail(f"resume.json {key} is not a mapping: {path}")
    for key in ("visits", "harness_use"):
        if not all(_is_count(n) for n in resumed.get(key, {}).values()):
            raise Fail(f"resume.json {key} counts are not integers: {path}")
    if not all(isinstance(v, str) for v in resumed.get("outputs", {}).values()):
        raise Fail(f"resume.json outputs are not strings: {path}")
    for key in ("transcript", "events"):
        items = resumed.get(key, [])
        if not isinstance(items, list):
            raise Fail(f"resume.json {key} is not a list: {path}")
        if not all(isinstance(item, dict) for item in cast("list[object]", items)):
            raise Fail(f"resume.json {key} has an entry that is not a mapping: {path}")
    prev = resumed.get("prev_step")
    if prev is not None and not isinstance(prev, str):
        raise Fail(f"resume.json prev_step is not a string: {path}")


def _pinned_paths(ledger: dict[str, Any]) -> set[str]:
    """Return every artifact path that a ledger entry pins.

    Args:
        ledger: The authoritative ledger record of completions.

    Returns:
        The relative paths, as the entries record them.
    """
    pinned: set[str] = set()
    for entry in (maybe_record(ledger.get("steps")) or {}).values():
        record = maybe_record(entry)
        artifacts = maybe_record(record.get("artifacts")) if record else None
        if artifacts:
            pinned.update(str(rel) for rel in artifacts)
    return pinned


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
    # A file a ledger entry pins is proof of a completed round, not scratch.
    pinned = _pinned_paths(ledger)
    required = step.get("require_file")
    if isinstance(required, str) and required and required not in pinned:
        require_inside(run.run_dir, required, "require_file").unlink(missing_ok=True)
    snapshot = maybe_record(step.get("snapshot"))
    if (
        snapshot
        and isinstance(snapshot.get("to"), str)
        and snapshot["to"]
        and snapshot["to"] not in pinned
    ):
        require_inside(run.run_dir, snapshot["to"], "snapshot.to").unlink(
            missing_ok=True
        )


def replay(
    run: Any,
    pending: dict[str, Any],
    transcript: list[dict[str, Any]],
    events: list[dict[str, Any]],
) -> str | dict[str, Any]:
    """Apply a pending commit and report where the run should continue.

    Args:
        run: The run being driven.
        pending: The pending commit.
        transcript: The transcript list to fill.
        events: The event list to fill.

    Returns:
        The step to continue at, or a finished result.

    Raises:
        Fail: The pending commit could not be applied.
    """
    _check_targets(run, pending)
    after = apply_pending(run, pending, _note, run.save_rotation)
    clear_pending(run.run_dir)
    transcript[:] = list(after.get("transcript", []))
    events[:] = list(after.get("events", []))
    if pending.get("kind") == KIND_TERMINAL:
        return result(
            run, str(pending.get("terminal_state", "completed")), transcript, events
        )
    current = str(after.get("current", run.pipe.start))
    if current in run.pipe.ends:
        # An edge into an end state finishes the run, as the resume snapshot does.
        verify_ledger(run, run.outputs, None)
        return result(run, current, transcript, events)
    return current


def _check_targets(run: Any, pending: dict[str, Any]) -> None:
    """Refuse a pending commit that names a step or end state this pipeline lacks.

    Args:
        run: The run being driven.
        pending: The pending commit, shape already checked.

    Raises:
        Fail: The step, the resume target or the terminal state is unknown.
    """
    if pending["step"] not in run.steps:
        raise Fail(f"pending commit names unknown step {pending['step']!r}")
    current = pending["resume_after"].get("current")
    if current not in (*run.steps, *run.pipe.ends):
        raise Fail(f"pending commit resumes at an unknown target {current!r}")
    if pending.get("kind") == KIND_TERMINAL and (
        pending.get("terminal_state") not in run.pipe.ends
    ):
        raise Fail(
            f"pending commit ends at an unknown state {pending.get('terminal_state')!r}"
        )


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


__all__ = [
    "REPAIR_FILENAME",
    "REPAIR_PENDING",
    "already_completed",
    "replay",
    "repair_from_evidence",
    "restore",
]
