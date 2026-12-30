# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The ledger: the run's authoritative record of what completed.

``ledger.json`` is the single source of truth for completions. Each entry names
the attempt that finished, proves it, and pins what it produced — the signal, the
model, a hash of the task prompt, hashes of the artifacts, and the commit the work
happened at. Older attempts stay on disk and are listed as superseded rather than
deleted, because they are the forensic record of a step that was retried.

Two design choices are load-bearing.

**Re-proving, not re-reading.** On resume every entry is re-proven against the
current state: outputs, task snapshots, and artifact hashes must still match. The
recorded commit is advisory evidence only: a commit that moved never stops a
resume. A ledger that is only read is a ledger that cannot detect a doctored run
directory.

**Deliberate exemptions.** Four cases are exempt, and each for a stated reason. A
file a later step *intentionally* rewrites — a snapshot's ``from``, which the
reviser edits in place — is exempt from the artifact pin, because its history is
versioned by the snapshot's ``to`` backup instead. The step being resumed is
exempt from the output pin, because its saved output is the interrupted attempt
and it is about to re-run. A ``require_file`` that several steps declare is pinned
only by the latest completion among them. When the step a caller names in
``may_unpin`` has a visit the ledger does not record, its ``require_file`` is not
pinned at all.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from glide.authority import LEDGER_FILENAME, load_ledger, task_files
from glide.errors import Fail
from glide.examine import exists, is_file
from glide.headpin import git_head
from glide.jsonio import (
    as_record,
    maybe_record,
    require_inside,
    require_mapping,
    run_relative_path,
    sha_file,
    sha_str,
    write_bytes_atomic,
    write_json_atomic,
)
from glide.makedir import make_dir

# The keys a findings-style report must leave non-empty to count as actionable.
# A report with neither is "nothing to do", which routes rather than fails.
_ACTIONABLE_KEYS = ("findings", "addressed_issues")

# The most a required artifact may hold and still be read to see whether it is
# empty. The agent decides its size.
MAX_ARTIFACT_BYTES = 64 * 1024 * 1024

# What a step's absent or unusable ``snapshot`` block reads as. A step definition
# is validated before it reaches here, so this is only ever an absent field.
_NO_FIELDS: dict[str, Any] = {}


def artifact_is_empty(path: Path) -> bool:
    """Whether a required artifact has no actionable content.

    A findings-style report is actionable when either defect findings or directly
    in-scope issue candidates remain. Any other artifact keeps the plain non-empty
    rule. An artifact above :data:`MAX_ARTIFACT_BYTES` counts as having content and
    is not read.

    Args:
        path: The artifact.

    Returns:
        Whether the artifact should be treated as "nothing to do".

    Raises:
        Fail: The artifact exists but could not be read.
    """
    try:
        if Path(path).stat().st_size > MAX_ARTIFACT_BYTES:
            return False
        text = Path(path).read_text(errors="replace")
    except OSError as err:
        raise Fail(f"required artifact is unreadable: {path}") from err
    try:
        report = json.loads(text)
    except (ValueError, RecursionError):
        return not text.strip()
    record = maybe_record(report)
    if record is not None and _ACTIONABLE_KEYS[0] in record:
        return not record.get(_ACTIONABLE_KEYS[0]) and not record.get(
            _ACTIONABLE_KEYS[1]
        )
    return not text.strip()


def note_completion(
    run: Any,
    step_id: str,
    signal: str,
    harness: str,
    *,
    task_path: Path | None = None,
    via: str | None = None,
    routed_to: str | None = None,
    stage_sha: str | None = None,
    repaired_at: str | None = None,
) -> None:
    """Record one authoritative completion proof for a step.

    The signal, harness, and task snapshot are recorded together, so downstream
    context can use the exact attempt that completed. Older task files stay on
    disk and are listed as superseded.

    Args:
        run: The run that completed the step.
        step_id: The step that completed.
        signal: The signal line the run log carried.
        harness: The harness id that did the work.
        task_path: The task file that was invoked, when there was one.
        via: How the completion was reached: an edge, an end, a skip, or a
            blocked signal.
        routed_to: Where the step routed to.
        stage_sha: Hash of the stage file that rendered the task.
        repaired_at: When an automatic repair wrote this entry, if it did.

    Raises:
        Fail: The ledger is unreadable or malformed, or the task file is missing.
    """
    run_dir = Path(run.run_dir)
    step = run.steps[step_id]
    artifacts: dict[str, Any] = {}
    # Fail closed on a corrupt snapshot: the step comes from a validated
    # pipeline, so a present-but-wrong-shape block is corruption, not absence.
    snapshot = as_record(step.get("snapshot"), "step snapshot") or _NO_FIELDS
    for rel in (step.get("require_file"), snapshot.get("to")):
        if not rel:
            continue
        candidate = require_inside(run_dir, rel, f"ledger: step {step_id} artifact")
        if is_file(candidate, f"ledger: step {step_id} artifact"):
            artifacts[rel] = {
                "bytes": candidate.stat().st_size,
                "sha256": sha_file(candidate),
            }
    ledger = _open_ledger(run_dir)
    # The latest completion goes last: verify_ledger reads it for a shared file.
    if step_id in ledger["order"]:
        ledger["order"].remove(step_id)
    ledger["order"].append(step_id)
    current = run_relative_path(run_dir, task_path) if task_path is not None else None
    task_sha = None
    if task_path is not None:
        candidate = Path(task_path)
        if not candidate.is_absolute():
            candidate = run_dir / candidate
        if not is_file(candidate, "completion task file"):
            raise Fail(f"completion task file is missing: {task_path}")
        task_sha = sha_file(candidate)
    superseded = [
        run_relative_path(run_dir, path)
        for path in task_files(run_dir, step_id)
        if run_relative_path(run_dir, path) != current
    ]
    entry: dict[str, Any] = {
        "signal": signal,
        "harness": harness,
        "authoritative": True,
        "agent": run.display_name(step_id, harness),
        "visits": run.visits.get(step_id, 0),
        "output_sha256": sha_str(run.outputs.get(step_id, "")),
        "artifacts": artifacts,
        "git_head": git_head(run.repo),
        "superseded_task_files": superseded,
    }
    if task_path is not None:
        entry["task_file"] = current
        entry["task_sha256"] = task_sha
    if stage_sha is not None:
        entry["stage_sha256"] = stage_sha
    if via is not None:
        entry["via"] = via
    if routed_to is not None:
        entry["routed_to"] = routed_to
    if repaired_at is not None:
        entry["repaired_at"] = repaired_at
    ledger["steps"][step_id] = entry
    write_json_atomic(run_dir / LEDGER_FILENAME, ledger)


def _open_ledger(run_dir: Path) -> dict[str, Any]:
    """Read the ledger, or start a fresh one.

    Args:
        run_dir: The run directory.

    Returns:
        The ledger mapping, with ``order`` and ``steps`` guaranteed present.

    Raises:
        Fail: An existing ledger is unreadable or malformed. A malformed ledger is
            never silently replaced: it is the only record of what completed.
    """
    ledger = load_ledger(run_dir)
    if ledger is not None:
        return ledger
    return {"order": [], "steps": {}}


def verify_ledger(
    run: Any,
    outputs: dict[str, str],
    current: str | None = None,
    *,
    may_unpin: str | None,
) -> None:
    """Re-prove every ledger entry against the current state.

    Raises:
        Fail: An entry names an unknown step, has lost its output, or has a
            changed output or artifact. The recorded commit is advisory: a moved
            commit is reported by the audit, never raised here.
    """
    run_dir = Path(run.run_dir)
    path = run_dir / LEDGER_FILENAME
    if not is_file(path, "ledger"):
        return
    ledger = load_ledger(run_dir)
    if ledger is None:
        return
    mutable: set[str] = set()
    for sid in run.steps:
        # Fail closed here too: a corrupt in-memory snapshot must raise rather
        # than silently drop its `from` exemption.
        source = (
            as_record(run.steps[sid].get("snapshot"), "step snapshot") or _NO_FIELDS
        )
        origin = source.get("from")
        if origin is not None:
            mutable.add(str(origin))
    latest = {
        Path(run.steps[sid]["require_file"]): sid
        for sid in ledger["order"]
        if isinstance(sid, str) and "require_file" in run.steps.get(sid, {})
    }
    # A count above the recorded one is a visit that has not completed. It may
    # have rewritten its step's file, which another step's entry can pin too.
    rewritten = None
    if may_unpin in run.steps and "require_file" in run.steps[may_unpin]:
        done = maybe_record(ledger["steps"].get(may_unpin, {"visits": 0})) or {}
        if type(n := done.get("visits")) is int and run.visits.get(may_unpin, 0) > n:
            rewritten = Path(run.steps[may_unpin]["require_file"])
    for sid in ledger["order"]:
        if not isinstance(sid, str):
            raise Fail("ledger: order contains a non-string step id")
        if sid not in run.steps or sid not in ledger["steps"]:
            raise Fail(f"ledger: entry for unknown step {sid!r}")
        entry = maybe_record(ledger["steps"][sid])
        if entry is None:
            raise Fail(f"ledger: entry for {sid!r} is not an object")
        run.prove_authority(sid)
        if sid not in outputs:
            raise Fail(f"ledger: step {sid} completed earlier but its output is gone")
        output_sha = entry.get("output_sha256")
        if not isinstance(output_sha, str) or not output_sha:
            raise Fail(f"ledger: step {sid} has no valid output hash")
        if sid != current and sha_str(outputs[sid]) != output_sha:
            raise Fail(f"ledger: step {sid} output changed since completion")
        exempt = mutable
        required = run.steps[sid].get("require_file")
        if required and (latest[Path(required)] != sid or Path(required) == rewritten):
            exempt = mutable | {required}
        _verify_artifacts(run_dir, sid, entry, exempt)
    unordered = sorted(set(ledger["steps"]) - set(ledger["order"]))
    if unordered:
        raise Fail(f"ledger: steps {unordered} have no order entry")


def _verify_artifacts(
    run_dir: Path, sid: str, entry: dict[str, Any], exempt: set[str]
) -> None:
    """Re-prove one entry's pinned artifacts.

    Args:
        run_dir: The run directory.
        sid: The step the entry belongs to.
        entry: The ledger entry.
        exempt: Paths a later step or a later visit rewrites, exempt from the pin.

    Raises:
        Fail: An artifact record is malformed, missing, or has changed.
    """
    artifacts = require_mapping(
        entry.get("artifacts", {}),
        f"ledger: step {sid} artifacts",
        f"ledger: step {sid} has invalid artifacts",
    )
    for rel, record in artifacts.items():
        # Keys arrive from decoded JSON, so they are always strings; the shape
        # check below is about the record, not the key.
        pinned = maybe_record(record)
        if (
            pinned is None
            or not isinstance(pinned.get("sha256"), str)
            or not pinned["sha256"]
        ):
            raise Fail(f"ledger: step {sid} has an invalid artifact record")
        if rel in exempt:
            continue
        path = require_inside(run_dir, rel, f"ledger: step {sid} artifact")
        if not is_file(path, f"ledger: step {sid} artifact"):
            raise Fail(f"ledger: step {sid} artifact {rel} is gone")
        if sha_file(path) != pinned["sha256"]:
            raise Fail(f"ledger: step {sid} artifact {rel} changed since completion")


def snapshot_before(run: Any, step_id: str) -> None:
    """Copy a step's ``snapshot.from`` to its ``snapshot.to``, once.

    The target is never overwritten, so the second round of a loop compares
    against what the *first* reviser received rather than against its own
    predecessor's edits.

    Args:
        run: The run about to invoke the step.
        step_id: The step whose snapshot to take.

    Raises:
        Fail: The copy failed, so the step must not start and edit the source.
    """
    snapshot = run.steps[step_id].get("snapshot")
    if not snapshot:
        return
    run_dir = Path(run.run_dir)
    src = require_inside(run_dir, snapshot["from"], "snapshot.from")
    dst = require_inside(run_dir, snapshot["to"], "snapshot.to")
    if exists(dst, "snapshot.to") or not exists(src, "snapshot.from"):
        return
    try:
        make_dir(dst.parent)
        write_bytes_atomic(dst, src.read_bytes())
    except OSError as err:
        raise Fail(f"step {step_id}: cannot copy {src} to {dst} ({err})") from err


__all__ = ["artifact_is_empty", "note_completion", "snapshot_before", "verify_ledger"]
