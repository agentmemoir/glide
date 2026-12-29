# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The two-tick repair protocol for a step that finished without a record.

A resume can find no completion record for the current step while the step's own
durable evidence says it finished: a signal line in its run log, nonce-matched to
its newest task snapshot, and its required artifact present. The repair takes two
ticks.

1. The first tick writes ``repair.json`` as ``pending``, then writes the step's
   log text as its output and records the completion through the crash journal
   (``via=auto-repair``, ``repaired_at``). It rewinds the resume state to the
   repaired step, writes the marker ``ok``, and removes it. The caller returns a
   non-halting ``repair_pending`` result and launches nothing.
2. The next tick re-proves the entry, routes from it, and starts the next step.

A failure at any boundary after the evidence is found records ``failed`` with the
reason and still returns ``repair_pending``; the next tick reads the marker and
retries the same step. The marker counts the attempts for one invocation. From
attempt ``MAX_ATTEMPTS`` on, or when the count cannot be saved, a failure stops the
resume with an error; a later resume tries once more, so a fixed cause heals.

A crash between the ledger write and the resume rewind is covered by reading
``pending`` or ``failed`` at the start of a resume: when the ledger holds the
repaired completion and the run has moved on, the marker is removed and the run
continues where it is. No evidence, or a corrupt marker, keeps the ordinary re-run
behaviour.
"""

from __future__ import annotations

import contextlib
import re
import time
from pathlib import Path
from typing import Any

from glide.authority import NONCE_MARKER, load_ledger, task_files
from glide.cliparse import note
from glide.errors import Fail, HookFailure, LoopCapUnrouted, UnusableFile
from glide.examine import is_file
from glide.jsonio import (
    maybe_record,
    read_json,
    require_inside,
    require_mapping,
    sha_file,
    write_json_atomic,
)
from glide.markdone import mark_done
from glide.repairmarker import (
    REPAIR_FILENAME,
    clear_marker,
    marker_path,
    read_marker,
)
from glide.runlog import latest_run_log, log_text
from glide.signals import find_signal, is_blocked, signal_head

# The non-halting result of a tick that wrote a repair and launched nothing.
REPAIR_PENDING = "repair_pending"

# A marker in one of these states means the next tick retries the repair.
RETRY_STATUSES = ("pending", "failed")

# The failed attempt that stops the resume. Earlier ones wait for the next tick.
MAX_ATTEMPTS = 3

# The per-invocation nonce token in a task file's footer.
_FOOTER_NONCE_RE = re.compile(r" `([^`\s]+)`")


def retry_step(run: Any, current: str) -> str | None:
    """Return the step a pending or failed repair marker names, if any.

    A marker for another step than the one the run is at, whose task hash the
    ledger entry of its step holds, is a repair that was recorded before the run
    moved on. It is removed, and the run continues where it is.

    Args:
        run: The run being driven.
        current: The step the resume state names.

    Returns:
        The step id, or ``None`` when no marker asks for a retry.

    Raises:
        Fail: The ledger is unreadable.
    """
    record = read_marker(run)
    if record is None or record.get("status") not in RETRY_STATUSES:
        return None
    step = record.get("step")
    if not isinstance(step, str) or not step:
        return None
    if step != current:
        steps = maybe_record((load_ledger(run.run_dir) or {}).get("steps")) or {}
        entry = maybe_record(steps.get(step)) or {}
        task_sha = (maybe_record(record.get("evidence")) or {}).get("task_sha256")
        if isinstance(task_sha, str) and task_sha == entry.get("task_sha256"):
            clear_marker(run)
            return None
    return step


def set_aside_marker(run: Any, current: str) -> None:
    """Remove a repair marker for another step than the one ``--from-step`` names.

    The marker only points at the step's task file and run log, which stay in the
    run directory. A resume at that step finds them again and repairs it.

    Args:
        run: The run being driven.
        current: The step named on the command line.

    Raises:
        Fail: The ledger is unreadable.
    """
    step = retry_step(run, current)
    if step is None or step == current:
        return
    clear_marker(run)
    note(
        f"repair of step {step!r} set aside, not recorded: --from-step names "
        f"{current!r}; its task file and run log are kept"
    )


def repair_from_evidence(run: Any, step_id: str) -> dict[str, Any] | None:
    """Record a finished step from its durable evidence, then pause the tick.

    The protocol is two ticks by design. This tick writes the step's output and
    its ledger entry through the crash journal, then rewinds the resume state to
    the same step, so no later step starts before the next tick re-proves the
    entry. A failure after evidence is found records ``failed`` and returns the
    record until the attempts run out; only a missing evidence set returns
    ``None``.

    Args:
        run: The run being driven.
        step_id: The current step, which has no completion record.

    Returns:
        The repair record when a repair was attempted, or ``None`` when no
        evidence exists and the caller should keep the re-run behaviour.

    Raises:
        Fail: The ``post_step`` hook refused, the step is at a round cap with no
            route, a file of the run is unusable, the attempts ran out, or the
            attempt count was not saved.
    """
    evidence = _evidence(run, step_id)
    if evidence is None:
        return None
    attempts = _earlier_attempts(run, step_id, evidence) + 1
    record: dict[str, Any] = {
        "status": "pending",
        "step": step_id,
        "evidence": evidence,
        "attempts": attempts,
        "attempted_at": _utc_now(),
        "error": None,
    }
    try:
        write_json_atomic(marker_path(run), record)
        mark_done(
            run,
            step_id,
            str(evidence["signal"]),
            via="auto-repair",
            repaired_at=record["attempted_at"],
        )
        _rewind_resume(run, step_id, evidence)
        record.update(status="ok", error=None, attempted_at=_utc_now())
        write_json_atomic(marker_path(run), record)
        clear_marker(run)
    except (HookFailure, LoopCapUnrouted, UnusableFile):
        # The post_step hook refused the completion, the step is at its round cap
        # with no on_exhausted, or no retry can use a file of the run. No retry is
        # queued, so the next resume stops at the same place.
        clear_marker(run)
        raise
    except (Fail, OSError) as err:
        record.update(status="failed", error=str(err), attempted_at=_utc_now())
        # The ledger entry may already exist and the resume may already point at
        # the next step, so pull it back before reporting. Both are best effort:
        # the marker is the durable retry signal.
        with contextlib.suppress(Fail, OSError):
            _rewind_resume(run, step_id, evidence)
        with contextlib.suppress(Fail, OSError):
            write_json_atomic(marker_path(run), record)
        saved = _earlier_attempts(run, step_id, evidence) == attempts
        if attempts >= MAX_ATTEMPTS or not saved:
            raise Fail(
                f"automatic repair of step {step_id!r} failed on attempt {attempts}: "
                f"{err}. Fix this cause, then resume: the resume tries the repair again"
            ) from err
    return record


def _earlier_attempts(run: Any, step_id: str, evidence: dict[str, Any]) -> int:
    """Return how many repairs of this same invocation the marker counts.

    Args:
        run: The run being driven.
        step_id: The step being repaired.
        evidence: The evidence found now. Another task hash is another invocation,
            which starts its own count.

    Returns:
        The count, or ``0`` when no marker holds a valid one for this invocation.
    """
    marker = read_marker(run) or {}
    earlier = maybe_record(marker.get("evidence")) or {}
    if (
        marker.get("step") != step_id
        or earlier.get("task_sha256") != evidence["task_sha256"]
    ):
        return 0
    count = marker.get("attempts")
    if isinstance(count, bool) or not isinstance(count, int):
        return 0
    return max(count, 0)


def _evidence(run: Any, step_id: str) -> dict[str, Any] | None:
    """Find durable proof that a step finished without a completion record.

    Args:
        run: The run being driven.
        step_id: The step to look for.

    Returns:
        The signal, its log, the task snapshot, and the required artifact, or
        ``None`` when the evidence is absent or unreadable. A blocked signal is
        not completion, and a signal without the task snapshot's nonce is not
        proof that the current attempt finished.
    """
    snapshot = task_snapshot(run, step_id)
    if snapshot is None:
        return None
    task_path, nonce = snapshot
    log_path = latest_run_log(run.run_dir, step_id)
    if log_path is None:
        return None
    try:
        text = log_text(log_path.read_bytes())
    except OSError:
        return None
    step = run.steps[step_id]
    when = list(step["when"]) if "when" in step else None
    signal = find_signal(text, when, nonce)
    if signal is None or is_blocked(signal_head(signal)):
        return None
    required = step.get("require_file")
    if isinstance(required, str) and required:
        try:
            candidate = require_inside(run.run_dir, required, "required artifact")
        except Fail:
            return None
        if not is_file(candidate, "required artifact"):
            return None
    return {
        "signal": signal,
        "log": log_path.name,
        "task_file": task_path.name,
        "task_sha256": sha_file(task_path),
        "required_file": required,
    }


def task_snapshot(run: Any, step_id: str) -> tuple[Path, str | None] | None:
    """Return the newest task snapshot and its nonce, when it has one.

    A legacy task file written before nonces existed has no footer; it returns
    ``None`` for the nonce and the repair matches the signal without one.

    Args:
        run: The run being driven.
        step_id: The step to look for.

    Returns:
        The path and nonce, or ``None`` when no readable task file exists.
    """
    names = task_files(run.run_dir, step_id)
    if not names:
        return None
    path = run.run_dir / names[-1]
    try:
        text = path.read_text(errors="replace")
    except OSError:
        return None
    # The engine appends its footer last, so the final marker is the live nonce.
    index = text.rfind(NONCE_MARKER)
    match = None
    if index >= 0:
        match = _FOOTER_NONCE_RE.match(text, index + len(NONCE_MARKER))
    return path, (match.group(1) if match else None)


def _rewind_resume(run: Any, step_id: str, evidence: dict[str, Any]) -> None:
    """Point the resume state back at the repaired step.

    ``mark_done`` advances the resume target. The repair must not start the next
    step on this tick, so the target is restored while its output stays written.
    The rewound state names the repaired invocation's task file and hash, as a
    pre-invocation snapshot does, so the next tick proves that round and no
    other: a commit's routing state carries no hash and proves nothing.

    Args:
        run: The run being driven.
        step_id: The repaired step.
        evidence: The evidence the repair recorded, with the task file and hash.

    Raises:
        Fail: The resume state is missing or unreadable.
    """
    path = run.run_dir / "resume.json"
    snapshot = require_mapping(
        read_json(path), "resume.json", f"cannot read {path.name}"
    )
    write_json_atomic(
        path,
        dict(
            snapshot,
            current=step_id,
            task_file=evidence["task_file"],
            task_sha256=evidence["task_sha256"],
        ),
    )


def _utc_now() -> str:
    """Return the current UTC time in the run's recorded format."""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


__all__ = [
    "REPAIR_FILENAME",
    "REPAIR_PENDING",
    "RETRY_STATUSES",
    "clear_marker",
    "marker_path",
    "read_marker",
    "repair_from_evidence",
    "retry_step",
    "set_aside_marker",
    "task_snapshot",
]
