# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Attempt authority: which task file actually completed a step.

A run directory keeps one task and one log file per attempt, so a step that was
retried has several task files on disk and only one of them is the attempt that
succeeded. ``ledger.json`` is the single authoritative record of which.

That matters because the failed attempts are not neutral. Each names the model
that ran it, so a later step that reads "the developer did X" from the wrong
file is being told a stale fact as if it were current — and a *model name* is
the kind of difference that reads as a finding. Downstream context therefore
reads the ledger's named snapshot, verbatim, with its hash verified, and the
authority notice tells the reader to ignore every other attempt.

Every read here is **fail-closed**. A missing, malformed, tampered, or
out-of-tree ledger entry raises rather than falling back to the stage template,
because a fallback would re-render history with today's model and today's stage
text — inventing the exact confusion the ledger exists to prevent.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from glide.errors import Fail, UnusableFile
from glide.examine import is_file
from glide.jsonio import (
    maybe_record,
    read_json,
    require_inside,
    require_mapping,
    require_names,
    sha_file,
    sha_str,
)

LEDGER_FILENAME = "ledger.json"

# The per-invocation nonce footer, appended to every task file. A signal line
# must carry the nonce as its own token, which is what stops a mid-run echo of
# the bare signal word from closing a session or routing a pipeline. The two
# examples use a placeholder for the nonce, never the live one: the footer is
# read in the console, and a live nonce beside a done-shaped word would let the
# console scan close the step.
NONCE_FOOTER = (
    "\n\n## Signal nonce for this invocation: `{nonce}`\n\n"
    "Append this nonce as a separate token after your signal word, e.g. "
    "`STAGE_DONE <nonce>` (use your own step's signal word; for signals with "
    "arguments put the nonce last, e.g. `REVIEW_DONE findings=<path> <nonce>`). "
    "A signal line without this exact nonce is ignored. Nonces quoted from "
    "earlier prompts are stale: use only this one. `*_BLOCKED` lines need no "
    "nonce.\n"
)

# The marker that opens the nonce footer, so a stored snapshot can be stripped
# back to the prompt the agent actually read.
NONCE_MARKER = "\n\n## Signal nonce for this invocation:"

# The notice prepended to a stored snapshot when it is reused downstream.
ATTEMPT_AUTHORITY = """## ATTEMPT AUTHORITY

The file containing this notice is the active attempt. This run keeps one task
file per attempt for forensics. `ledger.json` is the only authoritative
completion record: for any other completed step, use only the `task_file` named
in that step's ledger entry. Use the entry keyed by the step id, not the
newest-looking file. Every other task file is an incomplete or superseded
attempt. Never treat a superseded task file as a live requirement, instruction,
or model attribution. If task files disagree, the ledger entry wins. A
model-name difference between attempts is historical information, never a
finding and never a request to change models.
"""

# A task file's name shape: ``<step>-task-r<visit>.md``. Resuming writes
# ``<step>-resume-r<visit>.md``, which is why the resume variant is excluded
# from migration candidates.
TASK_NAME_RE = re.compile(r"^(?P<step>.+)-task-r(?P<visit>\d+)\.md$")


def task_files(run_dir: Path, step_id: str) -> list[str]:
    """Return a step's task-file names, oldest attempt first.

    The ordering is load-bearing: migration picks "the task file the recorded
    visit count names", so the list must be in visit order for a human reading a
    recovery report to make sense.

    Args:
        run_dir: The run directory.
        step_id: The step to list for.

    Returns:
        Names relative to the run directory, excluding resume variants. Resume
        prompts use a different infix, so the pattern never matches them.
    """
    found: list[tuple[int, str]] = []
    for path in Path(run_dir).glob("*.md"):
        match = TASK_NAME_RE.fullmatch(path.name)
        if match is not None and match.group("step") == step_id:
            found.append((int(match.group("visit")), path.name))
    return [name for _, name in sorted(found)]


def read_task_file(path: Path, step_id: str) -> str:
    """Read a step's task file, for a caller that needs its text.

    Args:
        path: The task file.
        step_id: The step it belongs to, for the error message.

    Returns:
        The file's text.

    Raises:
        Fail: The file cannot be read.
        UnusableFile: The file is not UTF-8.
    """
    try:
        return path.read_text()
    except (OSError, UnicodeDecodeError) as err:
        kind = UnusableFile if isinstance(err, UnicodeDecodeError) else Fail
        raise kind(
            f"task file {path} of step {step_id!r} cannot be read ({err}); run the "
            f"step again with --from-step {step_id}"
        ) from err


def strip_nonce_footer(text: str) -> str:
    """Remove the per-invocation nonce footer from a stored snapshot.

    The engine appends its footer last, so the final marker is cut. A quote of
    the marker earlier in the body is kept.

    The nonce is valid only for its own invocation. A downstream step that
    inherited it would see a live-looking token it could echo, and a stale nonce
    reused as a signal token would close the wrong session.

    Args:
        text: The stored task snapshot.

    Returns:
        The prompt as it stood before the footer was appended.
    """
    index = (text or "").rfind(NONCE_MARKER)
    if index < 0:
        return text or ""
    return text[:index].rstrip() + "\n"


def pinned_paths(ledger: dict[str, Any]) -> set[str]:
    """Return every artifact path that a ledger entry pins.

    A pinned artifact is proof of a completed round, so cleanup must not delete it.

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


def load_ledger(run_dir: Path) -> dict[str, Any] | None:
    """Read and shape-check the run ledger.

    Args:
        run_dir: The run directory.

    Returns:
        The ledger, or ``None`` when the run has none yet.

    Raises:
        Fail: The ledger exists but is unreadable, unparseable, or malformed.
            Failing closed is the point: a malformed completion record must not
            silently become a planned-model guess.
    """
    data = read_json(Path(run_dir) / LEDGER_FILENAME)
    if data is None:
        return None
    complaint = f"{LEDGER_FILENAME} has an invalid shape"
    record = require_mapping(data, LEDGER_FILENAME, complaint)
    if not isinstance(record.get("order"), list) or not isinstance(
        record.get("steps"), dict
    ):
        raise Fail(complaint)
    return record


def authoritative_attempt(run_dir: Path, step_id: str) -> dict[str, Any] | None:
    """Return the validated completion record for one step.

    This function is strictly read-only: it never migrates and never writes. A
    ledger entry that predates attempt authority is refused by name, and the
    caller decides whether to migrate it. Keeping the read path pure is what
    lets a dry-run preview, an audit, and a live resume all share it without any
    of them silently mutating run state.

    Args:
        run_dir: The run directory.
        step_id: The step to look up.

    Returns:
        The ledger entry, or ``None`` when the step has no entry.

    Raises:
        Fail: The entry is not an object, disagrees with itself, names a task
            file outside the run directory, names a file that is missing or has
            changed, or predates attempt authority.
    """
    ledger = load_ledger(run_dir)
    if ledger is None:
        return None
    entry = ledger["steps"].get(step_id)
    if entry is None:
        return None
    record = maybe_record(entry)
    if record is None:
        raise Fail(f"ledger entry for {step_id!r} is not an object")
    if not _has_authority(record):
        raise Fail(
            f"ledger entry for {step_id!r} predates attempt authority and has "
            "no task snapshot; run with --migrate-ledger to backfill it"
        )

    harness = record.get("harness")
    if not isinstance(harness, str) or not harness:
        raise Fail(f"ledger entry for {step_id!r} has no valid harness")
    signal = record.get("signal")
    if "signal" in record and (not isinstance(signal, str) or not signal):
        raise Fail(f"ledger entry for {step_id!r} has no valid signal")
    if record.get("authoritative") is True and "signal" not in record:
        raise Fail(f"ledger entry for {step_id!r} has no valid signal")
    agent = record.get("agent")
    if agent is not None and not isinstance(agent, str):
        raise Fail(f"ledger entry for {step_id!r} has a non-text agent")
    superseded = record.get("superseded_task_files", [])
    require_names(
        superseded,
        "superseded task files",
        f"ledger entry for {step_id!r} has invalid superseded task files",
    )
    if "task_file" in record:
        _verify_task_file(run_dir, step_id, record)
    return record


def _has_authority(entry: dict[str, Any]) -> bool:
    """Whether a ledger entry carries the attempt-authority fields.

    Args:
        entry: The ledger entry.

    Returns:
        Whether the entry names a task snapshot and proves it unchanged.
    """
    return (
        entry.get("authoritative") is True
        and isinstance(entry.get("task_file"), str)
        and isinstance(entry.get("task_sha256"), str)
    )


def _verify_task_file(run_dir: Path, step_id: str, entry: dict[str, Any]) -> None:
    """Prove a ledger entry's task snapshot is present and unchanged.

    Args:
        run_dir: The run directory.
        step_id: The step the entry belongs to.
        entry: The ledger entry.

    Raises:
        Fail: The path is malformed, escapes the run directory, has the wrong
            name, is missing, or no longer matches its recorded hash.
    """
    task_file = entry.get("task_file")
    if not isinstance(task_file, str) or not task_file:
        raise Fail(f"ledger entry for {step_id!r} has an invalid task_file")
    path = require_inside(run_dir, task_file, f"ledger task_file for {step_id!r}")
    match = TASK_NAME_RE.fullmatch(path.name)
    if match is None or match.group("step") != step_id:
        raise Fail(f"ledger task_file for {step_id!r} has the wrong name")
    if not is_file(path, f"ledger task_file for {step_id!r}"):
        raise Fail(f"ledger task_file for {step_id!r} is missing: {path.name}")
    expected = entry.get("task_sha256")
    if not isinstance(expected, str) or not expected:
        raise Fail(f"ledger entry for {step_id!r} has no task hash")
    actual = sha_file(path)
    if actual != expected:
        raise Fail(
            f"ledger task_file for {step_id!r} changed since completion "
            f"(expected {expected[:12]}, got {actual[:12]}); the authoritative "
            "snapshot no longer matches"
        )


def output_matches(entry: dict[str, Any], output: str) -> bool:
    """True when a ledger entry's recorded output still matches what we hold.

    Args:
        entry: The ledger entry.
        output: The output text held in memory.

    Returns:
        Whether the hashes agree. A missing or malformed recorded hash is not a
        match: it cannot prove completion.
    """
    recorded = entry.get("output_sha256")
    if not isinstance(recorded, str) or not recorded:
        return False
    try:
        return sha_str(output) == recorded
    except Exception:  # noqa: BLE001 - hashing must never crash recovery
        return False


__all__ = [
    "pinned_paths",
    "ATTEMPT_AUTHORITY",
    "LEDGER_FILENAME",
    "NONCE_FOOTER",
    "NONCE_MARKER",
    "TASK_NAME_RE",
    "authoritative_attempt",
    "load_ledger",
    "output_matches",
    "strip_nonce_footer",
    "task_files",
]
