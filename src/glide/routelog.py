# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Recording a step's outcome: the event, the transcript, and the commit.

Every routing outcome is journalled the same way, so a run cannot record one kind
of completion durably and another only in memory. The order is fixed:

1. Write the pending commit, carrying the full accepted output.
2. Apply the ledger, the rotation counter, and the resume state idempotently.
3. Clear the pending commit.

A crash at any boundary leaves the record on disk, and the next resume replays it
instead of invoking the harness again. The record carries the output *inline*
rather than by reference, because the whole point is to survive a crash that
cleared memory.
"""

from __future__ import annotations

import hashlib
import time
from pathlib import Path
from typing import Any

from glide.authority import load_ledger
from glide.commit import (
    COMMIT_VERSION,
    KIND_ADVANCE,
    KIND_TERMINAL,
    apply_pending,
    clear_pending,
    write_pending,
)
from glide.examine import is_file
from glide.jsonio import maybe_record, run_relative_path, sha_file, write_json_atomic
from glide.ledger import note_completion
from glide.outcomerecord import BLOCKED
from glide.repairmarker import clear_marker, read_marker
from glide.scratch import visit_record
from glide.signals import is_blocked, signal_head


def transcript_row(
    step_id: str, harness: str, agent: str, signal: str
) -> dict[str, Any]:
    """Build one transcript row.

    Args:
        step_id: The step that completed.
        harness: The harness id that did the work.
        agent: Its display name.
        signal: The signal line.

    Returns:
        The row.
    """
    return {"step": step_id, "harness": harness, "agent": agent, "signal": signal}


def build_event(
    step_id: str,
    harness: str,
    agent: str,
    task_path: Path,
    prompt: str,
    started: float,
    attempt: int,
    signal: str,
    skipped: list[tuple[str, str]],
    resume_file: str | None,
    meta: dict[str, Any],
    via_mirror: bool,
) -> dict[str, Any]:
    """Build the run event for one completed step.

    The event is the operator-facing audit record: which model ran, on which
    prompt, for how long, on which attempt, with which signal, and what it routed
    to. The prompt's hash is recorded rather than the prompt itself, because the
    task file is already on disk and hashed in the ledger.

    Args:
        step_id: The step that completed.
        harness: The harness id.
        agent: Its display name.
        task_path: The task file that was invoked.
        prompt: The exact prompt text.
        started: When the invocation began.
        attempt: The attempt number.
        signal: The signal line.
        skipped: The availability skips recorded for this step.
        resume_file: The resume prompt, when one was written.
        meta: The invoke info mapping.
        via_mirror: Whether the signal came from the console capture.

    Returns:
        The event.
    """
    event: dict[str, Any] = {
        "step": step_id,
        "harness": harness,
        "agent": agent,
        "task_file": str(task_path),
        "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest(),
        "duration_s": round(time.time() - started, 3),
        "visits": attempt,
        "signal": signal,
    }
    if skipped:
        event["skipped"] = [
            {"harness": harness_id, "missing_binary": binary}
            for harness_id, binary in skipped
        ]
    if resume_file:
        event["resume_file"] = resume_file
    if via_mirror:
        event["signal_via"] = "mirror"
    event.update({key: value for key, value in meta.items() if value is not None})
    return event


def write_resume(
    run: Any,
    current: str,
    transcript: list[dict[str, Any]],
    events: list[dict[str, Any]],
    *,
    task_file: Path | str | None = None,
    task_sha256: str | None = None,
) -> None:
    """Write the run's resume state.

    Written before every invocation and after every routing decision, so a crash
    at any point leaves a resume state that names the step to retry.

    Args:
        run: The run being driven.
        current: The step the run is at.
        transcript: The run's transcript so far.
        events: The run's events so far.
        task_file: The task file path, when recording an imminent invocation.
        task_sha256: The task file's SHA-256 digest, when computed.

    Returns:
        Nothing.
    """
    payload: dict[str, Any] = {
        "current": current,
        "outputs": dict(run.outputs),
        "visits": dict(run.visits),
        "harness_use": dict(run.harness_use),
        "prev_step": run.prev_step,
        "transcript": transcript,
        "events": events,
    }
    if task_file is not None:
        payload["task_file"] = run_relative_path(run.run_dir, Path(task_file))
    if task_sha256 is not None:
        payload["task_sha256"] = task_sha256
    elif task_file is not None:
        candidate = Path(task_file)
        if not candidate.is_absolute():
            candidate = run.run_dir / candidate
        if is_file(candidate, "resume task_file"):
            payload["task_sha256"] = sha_file(candidate)
    payload.update(_exempt_visit(run, current) | visit_record(run))
    write_json_atomic(run.run_dir / "resume.json", payload)


def _exempt_visit(run: Any, current: str) -> dict[str, Any]:
    """Name the visit a ``--from-step`` rerun exempts from the round cap.

    A resume finishes this visit with the exemption and gives it to no later one.

    Args:
        run: The run being driven.
        current: The step the resume state points at.

    Returns:
        The ``rerun_visit`` field, or nothing when ``current`` is not exempt.
    """
    if run.rerun_step != current:
        return {}
    return {"rerun_visit": {"step": current, "visit": run.visits[current]}}


def open_exempt_visit(run: Any, resumed: dict[str, Any], current: str) -> bool:
    """Whether the resume state's ``--from-step`` rerun visit is still open.

    A crash can leave a resume state older than the ledger. A visit the ledger holds
    is over, unless a ``*_BLOCKED`` signal ended it.
    """
    visit = run.visits.get(current)
    if resumed.get("rerun_visit") != {"step": current, "visit": visit}:
        return False
    steps = maybe_record((load_ledger(run.run_dir) or {}).get("steps")) or {}
    entry = maybe_record(steps.get(current)) or {}
    signal = str(entry.get("signal", ""))
    return entry.get("visits") != visit or is_blocked(signal_head(signal))


def _retire_marker(run: Any, step_id: str) -> None:
    """Drop a repair marker that names this step once a normal commit lands.

    A marker asks the next tick to retry its step. A completion accepted through
    the normal path ends that retry, and a marker left behind would rewind every
    later resume to the finished step.

    Args:
        run: The run being driven.
        step_id: The step whose completion was accepted.
    """
    marker = read_marker(run)
    if marker is not None and marker.get("step") == step_id:
        clear_marker(run)


def commit(
    run: Any,
    step_id: str,
    signal: str,
    harness: str,
    task_path: Path,
    output: str,
    *,
    via: str,
    routed_to: str,
    next_count: int,
    kind: str,
    transcript: list[dict[str, Any]],
    events: list[dict[str, Any]],
    current_on_resume: str,
    target: str | None = None,
    terminal_state: str | None = None,
    repaired_at: str | None = None,
) -> None:
    """Journal and apply one accepted completion.

    The rotation counter is advanced *here* and not before, so a step whose
    journal write fails does not silently consume a slot.

    Args:
        run: The run being driven.
        step_id: The step that completed.
        signal: The signal line.
        harness: The harness id.
        task_path: The task file that was invoked.
        output: The step's accepted output.
        via: How the step routed.
        routed_to: Where it routed.
        next_count: The rotation counter the accepted invocation persists, which
            accounts for any availability skips the plan recorded.
        kind: ``"advance"`` or ``"terminal"``.
        transcript: The run's transcript so far.
        events: The run's events so far.
        current_on_resume: The step the resume state should point at.
        target: The next step, for an advance.
        terminal_state: The terminal state name, for a terminal commit.
        repaired_at: When an automatic repair reached this completion, if one did.

    Returns:
        Nothing.
    """
    run.outputs[step_id] = output
    run.harness_use[step_id] = next_count
    resume_after = {
        "current": current_on_resume,
        "outputs": dict(run.outputs),
        "visits": dict(run.visits),
        "harness_use": dict(run.harness_use),
        "prev_step": step_id if kind == KIND_ADVANCE else run.prev_step,
        "transcript": list(transcript),
        "events": list(events),
    }
    if kind == KIND_TERMINAL and terminal_state != BLOCKED:
        # Names the finished attempt, so a resume that finds no run.json proves it
        # from the ledger. A blocked end stays unnamed: its step runs again.
        resume_after["task_file"] = run_relative_path(run.run_dir, task_path)
        resume_after["task_sha256"] = sha_file(task_path)
    if is_blocked(signal_head(signal)):
        # Only a blocked signal leaves the visit open. A declared end named
        # `blocked` records it.
        resume_after.update(_exempt_visit(run, current_on_resume) | visit_record(run))
    record: dict[str, Any] = {
        "version": COMMIT_VERSION,
        "kind": kind,
        "step": step_id,
        "signal": signal,
        "harness": harness,
        "task_file": run_relative_path(run.run_dir, task_path),
        "output": output,
        "via": via,
        "routed_to": routed_to,
        "harness_use_after": dict(run.harness_use),
        "resume_after": resume_after,
        "transcript_after": list(transcript),
        "events_after": list(events),
    }
    if kind == KIND_TERMINAL and terminal_state is not None:
        record["terminal_state"] = terminal_state
    if target is not None:
        record["next_current"] = target
    if repaired_at is not None:
        record["repaired_at"] = repaired_at
    write_pending(run.run_dir, record)
    if repaired_at is None:
        _retire_marker(run, step_id)
    apply_pending(run, record, note_completion, run.save_rotation)
    clear_pending(run.run_dir)


def result(
    run: Any, state: str, transcript: list[dict[str, Any]], events: list[dict[str, Any]]
) -> dict[str, Any]:
    """Build the run's result.

    The hook records travel with the result so a run stays reconstructible even
    when a host-local override changed which hooks ran.

    Args:
        run: The run being driven.
        state: The terminal state name.
        transcript: The run's transcript.
        events: The run's events.

    Returns:
        The result.
    """
    return {
        "run_id": run.run_id,
        "state": state,
        "transcript": transcript,
        "events": events,
        "hooks": run.hook_records(),
    }


__all__ = [
    "KIND_ADVANCE",
    "KIND_TERMINAL",
    "build_event",
    "commit",
    "result",
    "transcript_row",
    "write_resume",
]
