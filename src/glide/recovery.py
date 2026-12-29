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
3. **The resume snapshot alone.** Its ledger is re-proven against the current state
   first.

On every path, a step starts only when each step that all paths to it pass has a
completion record. See :func:`glide.dominate.require_predecessors`.

A stale pending commit with no resume state is also replayed, for the same
reason: a previous fresh start crashed mid-commit, and starting over would run
the harness twice.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

from glide.authority import load_ledger, output_matches
from glide.commit import (
    KIND_TERMINAL,
    apply_pending,
    check_resume_fields,
    clear_pending,
)
from glide.dominate import require_predecessors
from glide.errors import Fail
from glide.examine import is_file
from glide.journalproof import holds_journal, proven_pending
from glide.jsonio import maybe_record, require_inside, sha_file
from glide.ledger import verify_ledger
from glide.outcomerecord import BLOCKED
from glide.repair import (
    REPAIR_FILENAME,
    REPAIR_PENDING,
    clear_marker,
    repair_from_evidence,
    retry_step,
    set_aside_marker,
)
from glide.routelog import open_exempt_visit, result, write_resume
from glide.scratch import _clean_step_scratch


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
        Fail: The resume snapshot is corrupt, the ledger no longer proves, or a step
            before the one to go on at has no completion record.
    """
    if resumed is None:
        run.seed_rotation()
        pending = proven_pending(run, pipe.start)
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
        # An edge into an end state finished the run, so no commit is left to
        # replay, but the snapshot alone cannot vouch for one: a ledger entry
        # that routes here must prove the run got there.
        proven_pending(run, current)
        verify_ledger(run, run.outputs, None, may_unpin=None)
        if _ledger_routes_to_end(run, current) is None:
            raise Fail(f"resume names end state {current!r}, no routed ledger entry")
        return result(run, current, transcript, events)

    rerun = resumed.get("rerun") == current
    if rerun:
        set_aside_marker(run, current)

    if open_exempt_visit(run, resumed, current):
        # The --from-step rerun visit started and did not finish. Its journal, its
        # repair and the visit that runs it again keep the exemption it had.
        run.rerun_step = current
    expected_sha = resumed.get("task_sha256")
    if isinstance(expected_sha, str) and expected_sha:
        task_file = resumed.get("task_file")
        mismatch = True
        if isinstance(task_file, str) and task_file:
            label = f"resume task_file for {current!r}"
            try:
                candidate = require_inside(run.run_dir, task_file, label)
            except Fail:
                candidate = None
            # Outside the handlers: a file that cannot be examined stops the resume.
            mismatch = candidate is None or not is_file(candidate, label)
            if candidate is not None and not mismatch:
                try:
                    mismatch = sha_file(candidate) != expected_sha
                except Fail:
                    mismatch = True
        # A journal the ledger holds is replayed below, not cleared as abandoned.
        if mismatch and not holds_journal(run, current):
            ledger = load_ledger(run.run_dir) or {}
            _clean_step_scratch(run, ledger, current)
            verify_ledger(run, run.outputs, current, may_unpin=resumed.get("may_unpin"))
            return current

    pending = proven_pending(run, current, rerun=rerun)
    if pending is not None:
        replayed = replay(run, pending, transcript, events)
        run.rerun_step = None  # The exempt visit is recorded, so its exemption ends.
        if not rerun:
            return replayed
        if pending["step"] == current:
            del resumed["rerun"]  # So drive gives the recorded visit no exemption.
            return replayed
        # --from-step named another step: the commit is recorded, then that one runs.
        run.reframe = False
        if replayed != current:
            run.prev_step = resumed.get("prev_step")
        return current

    # A pending or failed repair marker names the step the next tick must retry,
    # even when a crash left the resume state pointing at the routed target. A step
    # named by --from-step wins over it.
    retry = None if rerun else retry_step(run, current)
    if retry is not None and retry in run.steps:
        require_predecessors(run, retry, "repair marker for")
        current = retry

    if rerun:
        run.reframe = False
    completed = (
        None
        if rerun
        else already_completed(run, current, run.visits.get(current), expected_sha)
    )
    if completed is not None:
        run.rerun_step = None  # The exempt visit is recorded, so its exemption ends.
        clear_marker(run)
        verify_ledger(run, run.outputs, current, may_unpin=None)
        # The step finished, so whatever it routes to is a fresh attempt.
        run.reframe = False
        routed = completed.get("routed_to")
        if routed in pipe.ends:
            if routed == BLOCKED:
                # A repaired blocked end stays unnamed once reported: its step
                # runs again.
                write_resume(run, current, transcript, events)
            return result(run, str(routed), transcript, events)
        if isinstance(routed, str) and routed in run.steps:
            require_predecessors(run, routed, "ledger routes to")
            run.prev_step, current = current, routed
            write_resume(run, current, transcript, events)
            return current
        raise Fail(f"ledger proves {current!r} completed but records no valid route")
    verify_ledger(run, run.outputs, current, may_unpin=resumed.get("may_unpin"))
    if rerun:
        return current
    record = repair_from_evidence(run, current) if expected_sha else None
    if record is not None:
        outcome = result(run, REPAIR_PENDING, transcript, events)
        outcome["repair"] = record
        return outcome
    return current


def _ledger_routes_to_end(run: Any, end: str) -> str | None:
    """Return a step whose ledger entry records a route into an end state.

    Args:
        run: The run being driven.
        end: The end state a resume snapshot names.

    Returns:
        The step id of an entry that routes to *end* and still proves, or
        ``None`` when no entry does, so the ledger cannot evidence the state.

    Raises:
        Fail: An entry that routes to *end* is malformed, tampered, or changed.
    """
    ledger = load_ledger(run.run_dir)
    if ledger is None:
        return None
    for sid in ledger["order"]:
        if not isinstance(sid, str) or sid not in ledger["steps"]:
            continue
        entry = maybe_record(ledger["steps"][sid])
        if entry is None or entry.get("routed_to") != end:
            continue
        attempt = run.prove_authority(sid)
        if attempt is not None and output_matches(attempt, run.outputs.get(sid, "")):
            return sid
    return None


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
    check_resume_fields(resumed, "resume.json", path)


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
        verify_ledger(run, run.outputs, None, may_unpin=None)
        return result(run, current, transcript, events)
    return current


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
