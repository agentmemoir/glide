# Copyright 2026 Agent Memoir Developers (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Reading what a step's harness actually spent, per CLI.

Each CLI records its own usage somewhere the engine does not own. Both readers
answer the same question — the calls made by one step — and both return
:class:`~glide.harness.usage.Usage`, so a caller never branches on the CLI.

**A missing record is never a failure.** These readers run after a step has
finished, and a CLI that moved its storage, renamed a field, or locked its
database must not fail a finished step over telemetry. Every unreadable
condition returns an empty :class:`Usage`, and the caller records that it found
nothing.

**Storage layout is not a stable contract.** ``opencode`` has already moved from
JSON files to SQLite, so nothing here hardcodes a table or column name. Both
readers go through a documented command instead: ``opencode session export`` for
OpenCode, and the CLI's own JSONL transcript for Command Code.

**Locating the right record is directory plus time, with a name for cmd.**
``opencode session list`` scopes by repository, not by directory, so the
directory filter here is ours: only entries whose ``directory`` names this
step's directory are considered. ``cmd`` sessions are launched with a unique
``-n`` display name and looked up by that name first; the header's ``cwd`` and
``timestamp`` plus the moment the step began are the documented fallback. Only
sessions that *started after* the step began are considered, and only the
newest matching candidate is read: an empty newest match is an empty record,
never a neighbour's numbers.
"""

from __future__ import annotations

import json
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from glide.harness.usage import Usage, as_float, as_items, as_mapping, calls_from_export
from glide.harness.usage_cmd import (
    CMD_TRANSCRIPTS,
    _cmd_transcript_by_name,
    _cmd_transcripts,
    cmd_project_slug,
    read_cmd,
)

# Every subprocess call is bounded, and the whole read is bounded too. A hung or
# wedged CLI must not hold a finished run open: the per-call timeout caps one
# call, the deadline caps their sum.
READ_TIMEOUT_S = 60
READ_DEADLINE_S = 15

# `opencode session export` prints a document this large for a long session.
# Anything bigger is a sign the session is not the one we are looking for.
MAX_EXPORT_BYTES = 64 * 1024 * 1024

# The CLIs whose usage this module can read. Anything else has no reader, which
# callers report as unsupported rather than as a failure.
READABLE_CLIS = frozenset({"opencode", "cmd"})


def _run(
    argv: list[str], cwd: Path | None = None, timeout: float = READ_TIMEOUT_S
) -> bytes | None:
    """Run one read-only CLI command and return its stdout.

    Args:
        argv: The command, as an argument list.
        cwd: The working directory for the child.
        timeout: Seconds to wait for this one call.

    Returns:
        The captured stdout, or ``None`` when the command failed, timed out, or
        is not installed. Callers treat ``None`` as "no record", never as an
        error to raise.
    """
    if timeout <= 0:
        return None
    try:
        result = subprocess.run(
            argv,
            capture_output=True,
            timeout=timeout,
            cwd=str(cwd) if cwd else None,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0 or len(result.stdout) > MAX_EXPORT_BYTES:
        return None
    return result.stdout


def _run_to_file(
    argv: list[str], cwd: Path | None = None, timeout: float = READ_TIMEOUT_S
) -> bytes | None:
    """Run one read-only CLI command whose output may exceed what a pipe holds.

    ``capture_output`` is not safe for the session export. On this platform a
    pipe silently truncates a large document: a 2.8 MB export arrived as 262 KB
    of cut-off JSON under a zero exit code, so the failure looked like a parse
    error rather than a transport one. Redirecting to a real file has no such
    ceiling.

    Args:
        argv: The command, as an argument list.
        cwd: The working directory for the child.
        timeout: Seconds to wait for this one call.

    Returns:
        The file's bytes, or ``None`` when the command failed, timed out, is not
        installed, or wrote more than :data:`MAX_EXPORT_BYTES`.
    """
    if timeout <= 0:
        return None
    with tempfile.TemporaryDirectory(prefix="glide-usage-") as scratch:
        target = Path(scratch) / "out.json"
        try:
            with target.open("wb") as handle:
                result = subprocess.run(
                    argv,
                    stdout=handle,
                    stderr=subprocess.DEVNULL,
                    timeout=timeout,
                    cwd=str(cwd) if cwd else None,
                )
        except (OSError, subprocess.TimeoutExpired):
            return None
        try:
            if result.returncode != 0:
                return None
            if target.stat().st_size > MAX_EXPORT_BYTES:
                return None
        except OSError:
            return None
        try:
            return target.read_bytes()
        except OSError:
            return None


def _remaining(deadline: float) -> float:
    """Return seconds left until a monotonic deadline, floored at zero."""
    return max(0.0, deadline - time.monotonic())


def opencode_sessions(cwd: Path, since: float) -> list[str]:
    """List OpenCode session ids started in one directory after a moment.

    ``opencode session list`` scopes by repository, not by directory: sessions
    from any clone or worktree of the same repository appear together. The
    directory filter here is therefore ours, read from the listing's own
    ``directory`` field. Entries without a matching directory are not this
    step's, even when their timestamps fall inside the window.

    Args:
        cwd: The directory the step ran in.
        since: Epoch seconds taken before the step started. Only sessions
            created at or after this moment are returned.

    Returns:
        Session ids, newest first. Empty when the CLI is unavailable or the
        output cannot be read.
    """
    deadline = time.monotonic() + READ_DEADLINE_S
    raw = _run(
        ["opencode", "session", "list", "--format", "json", "--max-count", "50"],
        cwd=cwd,
        timeout=min(READ_TIMEOUT_S, _remaining(deadline)),
    )
    if raw is None:
        return []
    try:
        payload = json.loads(raw)
    except ValueError:
        return []
    ids: list[str] = []
    for entry in as_items(payload):
        record = as_mapping(entry)
        session_id = str(record.get("id") or "")
        if not session_id:
            continue
        listed_dir = record.get("directory")
        if not isinstance(listed_dir, str):
            continue
        try:
            matches_dir = Path(listed_dir) == cwd or (
                Path(listed_dir).resolve() == cwd.resolve()
            )
        except OSError:
            continue
        if not matches_dir:
            continue
        # The listing prints `created` as a flat millisecond field. Read the
        # nested spelling too, because the export document nests the same two
        # values under `time` and the two shapes are easy to confuse.
        created = record.get("created")
        if not created:
            created = as_mapping(record.get("time")).get("created")
        created_at = as_float(created) / 1000.0
        if created_at >= since:
            ids.append(session_id)
    return ids


def read_opencode(cwd: Path, since: float) -> Usage:
    """Read every call ``opencode`` made for one step.

    Every attempt creates a new session: the launchers never pass ``--continue``
    or ``--session``, so an older in-window session is a neighbour, not an
    earlier attempt of this step. Only the newest matching session is read; when
    its export is missing or holds no calls, the record is empty rather than a
    neighbour's numbers. The whole read shares one wall-clock deadline.

    Args:
        cwd: The directory the step ran in.
        since: Epoch seconds taken before the step started.

    Returns:
        The calls, or an empty :class:`Usage` when none can be read.
    """
    deadline = time.monotonic() + READ_DEADLINE_S
    candidates = opencode_sessions(cwd, since)
    if not candidates:
        return Usage()
    raw = _run_to_file(
        ["opencode", "session", "export", candidates[0]],
        cwd=cwd,
        timeout=min(READ_TIMEOUT_S, _remaining(deadline)),
    )
    if raw is None:
        return Usage()
    try:
        payload: Any = json.loads(raw)
    except ValueError:
        return Usage()
    return calls_from_export(payload)


def read_usage(
    cli: str, cwd: Path, since: float, session_name: str | None = None
) -> Usage:
    """Read what one step's harness spent, for whichever CLIs can report it.

    Args:
        cli: The CLI word.
        cwd: The directory the step ran in.
        since: Epoch seconds taken before the step started. Callers must capture
            this before launching the harness; there is no safe default, because
            a timestamp taken afterwards can never match the session it seeks.
        session_name: The display name passed to ``cmd -n`` at launch, for an
            exact transcript lookup. Ignored by other CLIs.

    Returns:
        The calls, or an empty :class:`Usage` when the CLI has no reader or the
        record cannot be read. Never raises: telemetry must not fail a step.
    """
    try:
        if cli == "opencode":
            return read_opencode(cwd, since)
        if cli == "cmd":
            return read_cmd(cwd, since, session_name)
    except Exception:  # noqa: BLE001 - telemetry cannot fail a step
        return Usage()
    return Usage()


def home_transcripts_dir() -> Path:
    """Return where Command Code keeps transcripts, for an operator to inspect.

    Returns:
        The directory path.
    """
    return Path("~").expanduser() / CMD_TRANSCRIPTS


__all__ = [
    "CMD_TRANSCRIPTS",
    "MAX_EXPORT_BYTES",
    "READ_DEADLINE_S",
    "READ_TIMEOUT_S",
    "READABLE_CLIS",
    "_cmd_transcript_by_name",
    "_cmd_transcripts",
    "cmd_project_slug",
    "home_transcripts_dir",
    "opencode_sessions",
    "read_cmd",
    "read_opencode",
    "read_usage",
]
