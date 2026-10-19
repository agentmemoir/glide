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

import time
from typing import Any

from glide.authority import load_ledger, output_matches
from glide.commit import KIND_TERMINAL, apply_pending, clear_pending, read_pending
from glide.errors import Fail
from glide.jsonio import (
    maybe_record,
    read_json,
    require_inside,
    require_mapping,
    sha_file,
    write_json_atomic,
)
from glide.ledger import verify_ledger
from glide.markdone import mark_done
from glide.routelog import result, write_resume
from glide.runlog import latest_run_log, log_text
from glide.signals import find_signal, is_blocked, signal_head

# The atomic repair record, beside the resume state.
REPAIR_FILENAME = "repair.json"

# The non-halting result of a tick that wrote a repair and launched nothing.
REPAIR_PENDING = "repair_pending"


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
    if snapshot is None or snapshot.get("current") not in run.steps:
        raise Fail("resume.json is corrupt or its step resolves nowhere")
    resumed = snapshot
    run.outputs = dict(resumed.get("outputs", {}))
    run.visits = {str(k): int(v) for k, v in dict(resumed.get("visits", {})).items()}
    run.merge_rotation(resumed)
    run.prev_step = resumed.get("prev_step")
    current = str(resumed["current"])
    transcript[:] = list(resumed.get("transcript", []))
    events[:] = list(resumed.get("events", []))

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

    completed = already_completed(run, current)
    if completed is not None:
        (run.run_dir / REPAIR_FILENAME).unlink(missing_ok=True)
        routed = completed.get("routed_to")
        if routed in pipe.ends:
            return result(run, str(routed), transcript, events)
        if isinstance(routed, str) and routed in run.steps:
            run.prev_step, current = current, routed
            write_resume(run, current, transcript, events)
    verify_ledger(run, run.outputs, current)
    if repair_from_evidence(run, current):
        return result(run, REPAIR_PENDING, transcript, events)
    return current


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
    required = step.get("require_file")
    if isinstance(required, str) and required:
        (run.run_dir / required).unlink(missing_ok=True)
    snapshot = maybe_record(step.get("snapshot"))
    if snapshot and isinstance(snapshot.get("to"), str) and snapshot["to"]:
        (run.run_dir / snapshot["to"]).unlink(missing_ok=True)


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
    return str(after.get("current", run.pipe.start))


def repair_from_evidence(run: Any, step_id: str) -> bool:
    """Record a finished step from its durable evidence, then pause the tick.

    The repair is two ticks by design. This tick writes the step's output and its
    ledger entry through the crash journal, then rewinds the resume state to the
    same step, so no later step starts before the next tick re-proves the entry.

    Args:
        run: The run being driven.
        step_id: The current step, which has no completion record.

    Returns:
        Whether a repair was attempted. ``False`` means no evidence exists and the
        caller should keep the ordinary re-run behaviour.

    Raises:
        Fail: The repair record or the resume state cannot be written. This is the
            run's own state, so a failure here must stop rather than loop.
    """
    evidence = _evidence(run, step_id)
    if evidence is None:
        return False
    now = _utc_now()
    record: dict[str, Any] = {
        "status": "pending",
        "step": step_id,
        "evidence": evidence,
        "attempted_at": now,
        "error": None,
    }
    write_json_atomic(run.run_dir / REPAIR_FILENAME, record)
    try:
        mark_done(
            run,
            step_id,
            str(evidence["signal"]),
            via="auto-repair",
            repaired_at=now,
        )
        _rewind_resume(run, step_id)
        record.update(status="ok", error=None, attempted_at=_utc_now())
        write_json_atomic(run.run_dir / REPAIR_FILENAME, record)
        (run.run_dir / REPAIR_FILENAME).unlink(missing_ok=True)
    except (Fail, OSError) as err:
        record.update(status="failed", error=str(err), attempted_at=_utc_now())
        write_json_atomic(run.run_dir / REPAIR_FILENAME, record)
    return True


def _evidence(run: Any, step_id: str) -> dict[str, Any] | None:
    """Find durable proof that a step finished without a completion record.

    Args:
        run: The run being driven.
        step_id: The step to look for.

    Returns:
        The signal, log name, and required artifact, or ``None`` when the evidence
        is absent or unreadable. A blocked signal is not completion.
    """
    log_path = latest_run_log(run.run_dir, step_id)
    if log_path is None:
        return None
    try:
        text = log_text(log_path.read_bytes())
    except OSError:
        return None
    step = run.steps[step_id]
    when = list(step["when"]) if "when" in step else None
    signal = find_signal(text, when)
    if signal is None or is_blocked(signal_head(signal)):
        return None
    required = step.get("require_file")
    if isinstance(required, str) and required:
        try:
            candidate = require_inside(run.run_dir, required, "required artifact")
        except Fail:
            return None
        if not candidate.is_file():
            return None
    return {"signal": signal, "log": log_path.name, "required_file": required}


def _rewind_resume(run: Any, step_id: str) -> None:
    """Point the resume state back at the repaired step.

    ``mark_done`` advances the resume target. The repair must not start the next
    step on this tick, so the target is restored while its output stays written.

    Args:
        run: The run being driven.
        step_id: The repaired step.

    Raises:
        Fail: The resume state is missing or unreadable.
    """
    path = run.run_dir / "resume.json"
    snapshot = require_mapping(
        read_json(path), "resume.json", f"cannot read {path.name}"
    )
    if snapshot.get("current") == step_id:
        return
    write_json_atomic(path, dict(snapshot, current=step_id))


def _utc_now() -> str:
    """Return the current UTC time in the run's recorded format."""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def already_completed(run: Any, step_id: str) -> dict[str, Any] | None:
    """Return a step's entry when its output already proves it completed.

    Args:
        run: The run being driven.
        step_id: The step to check.

    Returns:
        The ledger entry when it proves completion, else ``None``. An unprovable
        entry is treated as "not completed", which is the safe direction: the
        step re-runs rather than advancing on a record that cannot be trusted.
    """
    try:
        attempt = run.prove_authority(step_id)
    except Fail:
        return None
    if attempt is None or step_id not in run.outputs:
        return None
    return attempt if output_matches(attempt, run.outputs[step_id]) else None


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
