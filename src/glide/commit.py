# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The crash journal: one pending commit, written before anything else.

Accepting a signal touches three durable files — the ledger, the rotation counter,
and the resume state. A crash between them leaves a run that is *partly* recorded,
and the next resume cannot tell whether the harness succeeded.

So the order is fixed. Write ``.pending-commit.json`` first, carrying the full
accepted output; then apply the three files idempotently; then clear the pending
record. A crash at any boundary leaves the pending record on disk, and the next
resume replays it instead of invoking the harness again.

The record carries the **full accepted output**, not a reference to it, because
the whole point is to survive a crash that cleared memory. A reference would be
useless exactly when it is needed.

Applying is idempotent: the ledger write overwrites the same entry, the rotation
write sets the same counts, and the resume write replaces the same snapshot. So
replaying twice is the same as replaying once.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

from glide.errors import Fail
from glide.jsonio import (
    maybe_record,
    nested_record,
    read_json,
    require_mapping,
    write_json_atomic,
)
from glide.nesting import JOURNAL_NESTING
from glide.rotation import merge_counts

# Journal format version. Bumped when the record shape changes incompatibly.
COMMIT_VERSION = 1

# The pending record, inside the run directory.
PENDING_FILENAME = ".pending-commit.json"

# Keys every pending record must carry. A record missing any of them cannot be
# replayed, and guessing at it would advance a run on incomplete evidence.
REQUIRED_KEYS = ("step", "signal", "harness", "task_file", "resume_after")

# The two kinds of commit: advance to another step, or end the run.
KIND_ADVANCE = "advance"
KIND_TERMINAL = "terminal"


def pending_path(run_dir: Path) -> Path:
    """Return the pending-commit path for a run.

    Args:
        run_dir: The run directory.

    Returns:
        The path. Nothing is created here.
    """
    return Path(run_dir) / PENDING_FILENAME


def write_pending(run_dir: Path, record: dict[str, Any]) -> None:
    """Write the pending-commit record.

    Args:
        run_dir: The run directory.
        record: The commit to replay.

    Raises:
        Fail: The record could not be written. The caller must not proceed to
            invoke a harness on a journal it cannot write — the journal is the
            only thing that makes the next crash recoverable.
    """
    try:
        write_json_atomic(pending_path(run_dir), record, max_nesting=JOURNAL_NESTING)
    except Fail as err:
        raise Fail(f"cannot write the pending commit ({err})") from err


def read_pending(run_dir: Path) -> dict[str, Any] | None:
    """Read the pending-commit record, failing closed on anything unusable.

    Args:
        run_dir: The run directory.

    Returns:
        The record, or ``None`` when there is none.

    Raises:
        Fail: The record exists but has an unsupported version or is missing a
            required key. A present-but-unusable journal is treated as a halt,
            not as "no journal": a run that crashed mid-commit must not start
            over and run the harness a second time.
    """
    data = read_json(pending_path(run_dir), max_nesting=JOURNAL_NESTING)
    if data is None:
        return None
    path = pending_path(run_dir)
    complaint = f"pending commit has an unsupported version: {path.name}"
    record = require_mapping(data, "pending commit", complaint)
    if record.get("version") != COMMIT_VERSION:
        raise Fail(complaint)
    for key in REQUIRED_KEYS:
        if key not in record:
            raise Fail(f"pending commit missing {key!r}: {path.name}")
    _check_shape(record, path.name)
    return record


def _check_shape(record: dict[str, Any], name: str) -> None:
    """Refuse a pending record whose fields are not the shape a commit writes.

    Args:
        record: The decoded record, with its required keys present.
        name: The file name, for the message.

    Raises:
        Fail: A field has the wrong type or value.
    """
    for key in ("step", "signal", "harness", "task_file"):
        if not isinstance(record[key], str):
            raise Fail(f"pending commit {key!r} is not text: {name}")
    for key in ("via", "routed_to", "repaired_at"):
        if not isinstance(record.get(key), (str, type(None))):
            raise Fail(f"pending commit {key!r} is not text: {name}")
    if not record["step"]:
        raise Fail(f"pending commit names no step: {name}")
    if record.get("kind") not in (KIND_ADVANCE, KIND_TERMINAL):
        raise Fail(f"pending commit has an unknown kind {record.get('kind')!r}: {name}")
    if not isinstance(record["resume_after"], dict):
        raise Fail(f"pending commit resume snapshot is not a mapping: {name}")
    check_resume_fields(
        cast("dict[str, Any]", record["resume_after"]),
        "pending commit resume snapshot",
        name,
    )
    if "output" in record and not isinstance(record["output"], str):
        raise Fail(f"pending commit output is not text: {name}")
    if record["kind"] == KIND_TERMINAL and not isinstance(
        record.get("terminal_state"), str
    ):
        raise Fail(f"pending commit has no terminal_state: {name}")


def _is_count(value: object) -> bool:
    """Return whether a visit or rotation count is a non-negative integer."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def check_resume_fields(
    snapshot: dict[str, Any], label: str, source: Path | str
) -> None:
    """Refuse a resume snapshot whose fields are not the shape the engine writes.

    Args:
        snapshot: The decoded snapshot, from ``resume.json`` or a pending commit.
        label: The snapshot's name, for the message.
        source: The file it came from, for the message.

    Raises:
        Fail: A field has the wrong shape.
    """
    for key in ("outputs", "visits", "harness_use"):
        if not isinstance(snapshot.get(key, {}), dict):
            raise Fail(f"{label} {key} is not a mapping: {source}")
    for key in ("visits", "harness_use"):
        if not all(_is_count(n) for n in snapshot.get(key, {}).values()):
            raise Fail(f"{label} {key} counts are not integers: {source}")
    if not all(isinstance(v, str) for v in snapshot.get("outputs", {}).values()):
        raise Fail(f"{label} outputs are not strings: {source}")
    for key in ("transcript", "events"):
        items = snapshot.get(key, [])
        if not isinstance(items, list):
            raise Fail(f"{label} {key} is not a list: {source}")
        if not all(isinstance(item, dict) for item in cast("list[object]", items)):
            raise Fail(f"{label} {key} has an entry that is not a mapping: {source}")
    visit = snapshot.get("snapshot_visit")
    if visit is not None:
        fields = maybe_record(visit) or {}
        flags = (fields.get("from"), fields.get("to"))
        if not isinstance(fields.get("step"), str) or not all(
            isinstance(flag, bool) for flag in flags
        ):
            raise Fail(f"{label} snapshot_visit is not a step and two flags: {source}")
    prev = snapshot.get("prev_step")
    if prev is not None and not isinstance(prev, str):
        raise Fail(f"{label} prev_step is not a string: {source}")


def clear_pending(run_dir: Path) -> None:
    """Remove the pending-commit record once it has been applied.

    Args:
        run_dir: The run directory.

    Raises:
        Fail: The record exists but could not be removed. Leaving it behind
            would replay an already-applied commit on the next resume.
    """
    try:
        pending_path(run_dir).unlink()
    except FileNotFoundError:
        return
    except OSError as err:
        raise Fail(f"cannot clear the pending commit ({err})") from err


def resume_outputs(run_dir: Path, snapshot: dict[str, Any]) -> dict[str, Any]:
    """Return the step outputs a resume must prove against the ledger.

    A crash after the ledger write leaves a resume snapshot from before the step ran.
    While a pending commit waits, the run will hold the commit's outputs, so the
    check uses those instead of the snapshot's.

    Args:
        run_dir: The run directory.
        snapshot: The resume snapshot.

    Returns:
        The outputs to verify against.

    Raises:
        Fail: The pending commit's resume snapshot has no mapping of outputs.
    """
    pending = read_pending(Path(run_dir))
    if pending is None:
        return dict(snapshot.get("outputs", {}))
    resume_after = require_mapping(
        pending.get("resume_after"),
        "pending commit resume snapshot",
        "pending commit has no resume snapshot",
    )
    outputs = dict(nested_record(resume_after, "outputs", "resume outputs"))
    if "output" in pending:
        outputs[str(pending["step"])] = pending["output"]
    return outputs


def apply_pending(
    run: Any,
    record: dict[str, Any],
    note: Callable[..., None],
    save_rotation: Callable[[], None],
) -> dict[str, Any]:
    """Apply a pending commit to the ledger, the rotation counter, and resume.

    Idempotent, and used for both the normal commit path and crash recovery. The
    in-memory run state is restored from the record first, so the ledger's output
    hash is computed over the *accepted* output even when a crash cleared it.

    Args:
        run: The run to advance.
        record: The commit to apply.
        note: Callable recording one completion, matching
            :func:`glide.ledger.note_completion`.
        save_rotation: Callable persisting the run's rotation counts.

    Returns:
        The resume snapshot that was applied.

    Raises:
        Fail: The record carries no resume snapshot, or its counts are unusable.
            A present-but-wrong-shape ``outputs``, ``visits``, or
            ``harness_use`` map raises ``pending commit has bad counts``: the
            outputs path previously escaped as an uncaught ``TypeError``.
    """
    step = record["step"]
    resume_after = require_mapping(
        record.get("resume_after"),
        "pending commit resume snapshot",
        "pending commit has no resume snapshot",
    )
    try:
        base_outputs = nested_record(resume_after, "outputs", "resume outputs")
    except Fail as err:
        raise Fail(f"pending commit has bad counts ({err})") from err
    if "output" in record:
        outputs = dict(base_outputs)
        outputs[step] = record["output"]
        resume_after = dict(resume_after, outputs=outputs)
        run.outputs = dict(outputs)
    else:
        run.outputs = dict(base_outputs)
    try:
        visits = nested_record(resume_after, "visits", "resume visits")
        harness_use = nested_record(resume_after, "harness_use", "resume harness_use")
        run.visits = {str(k): int(v) for k, v in visits.items()}
        # Max-merge rather than replace. The run already holds the durable
        # counters — seeded or merged on the resume path — and a replay can run
        # after another run has advanced them. A snapshot that is behind must
        # never lower them, or a later run re-picks a model already used.
        run.harness_use = merge_counts(
            run.harness_use, {str(k): int(v) for k, v in harness_use.items()}
        )
    except (Fail, TypeError, ValueError) as err:
        raise Fail(f"pending commit has bad counts ({err})") from err
    run.prev_step = resume_after.get("prev_step")
    run.snapshot_visit = resume_after.get("snapshot_visit")
    task_file = record.get("task_file")
    task_path = Path(run.run_dir) / str(task_file) if task_file else None
    note(
        run,
        step,
        record["signal"],
        record["harness"],
        task_path=task_path,
        via=record.get("via"),
        routed_to=record.get("routed_to"),
        repaired_at=record.get("repaired_at"),
    )
    if run.persist_rotation:
        if not run.rotation_key:
            raise Fail("rotation persistence needs a key")
        save_rotation()
    write_json_atomic(Path(run.run_dir) / "resume.json", resume_after)
    return resume_after


__all__ = [
    "COMMIT_VERSION",
    "KIND_ADVANCE",
    "KIND_TERMINAL",
    "PENDING_FILENAME",
    "REQUIRED_KEYS",
    "apply_pending",
    "check_resume_fields",
    "clear_pending",
    "resume_outputs",
    "pending_path",
    "read_pending",
    "write_pending",
]
