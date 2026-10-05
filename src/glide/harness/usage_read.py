# Copyright 2026 Agent Memoir Developers (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Reading what a step's harness actually spent, per CLI.

Each CLI records its own usage somewhere the engine does not own, so this module
knows where to look for ``opencode`` and for ``cmd``. Both readers answer the
same question — the calls made by one step — and both return
:class:`~glide.harness.usage.Usage`, so a caller never branches on the CLI.

**A missing record is never a failure.** These readers run after a step has
already succeeded, and a CLI that moved its storage, renamed a field, or locked
its database must not fail a finished step over telemetry. Every unreadable
condition returns an empty :class:`Usage`, and the caller records that it found
nothing.

**Storage layout is not a stable contract.** ``opencode`` has already moved from
JSON files to SQLite, so nothing here hardcodes a table or column name. Both
readers go through a documented command instead: ``opencode session export`` for
OpenCode, and the CLI's own JSONL transcript for Command Code.

**Locating the right record is a time-window question, not an identity one.**
Neither CLI's root launcher accepts a name for a new session, so a step's
transcript cannot be labelled at launch and looked up by that label later. Both
readers instead bound the search by working directory and by a timestamp taken
before the step ran, which is what makes a neighbouring session in the same
project collectable by mistake. The window is the whole defence, so it is
narrow: only sessions that *started after* the step began are considered.
"""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from glide.harness.usage import (
    CallUsage,
    Usage,
    as_float,
    as_items,
    as_mapping,
    call_from_mapping,
    calls_from_export,
)

# Every read is bounded. A hung or wedged CLI must not hold a finished run open.
READ_TIMEOUT_S = 60

# `opencode session export` prints a document this large for a long session.
# Anything bigger is a sign the session is not the one we are looking for.
MAX_EXPORT_BYTES = 64 * 1024 * 1024

# The CLIs whose usage this module can read. Anything else has no reader, which
# callers report as unsupported rather than as a failure.
READABLE_CLIS = frozenset({"opencode", "cmd"})

# Where each CLI keeps its transcripts, relative to the user's home directory.
# Command Code nests one directory per project, named after the working
# directory with every path separator and dot replaced by a dash. That
# derivation is reproduced by ``cmd_project_slug`` below rather than trusted as
# a documented contract, because it is inferred from the directory names
# themselves.
CMD_TRANSCRIPTS = Path(".commandcode") / "projects"


def cmd_project_slug(cwd: Path) -> str:
    """Return the transcript directory name for one working directory.

    Command Code groups transcripts under a project slug and does not publish
    the derivation, so it was recovered by reading the slug against the ``cwd``
    header every transcript carries. Across every transcript on the machine that
    was read from, one rule matched all of them: lowercase the path, replace each
    run of characters that is not a letter or digit with a single dash, and trim
    the dashes. Case folding matters as much as the separator, because a
    capital letter in the path becomes a dash rather than surviving.

    The rule is inferred, not contracted. A slug that does not resolve yields no
    usage record rather than an error, so a future change to the derivation
    degrades to "no record" instead of a wrong number.

    Args:
        cwd: The directory the session ran in.

    Returns:
        The slug directory name.
    """
    return re.sub(r"[^a-z0-9]+", "-", str(cwd).lower()).strip("-")


def _run(argv: list[str], cwd: Path | None = None) -> bytes | None:
    """Run one read-only CLI command and return its stdout.

    Args:
        argv: The command, as an argument list.
        cwd: The working directory for the child.

    Returns:
        The captured stdout, or ``None`` when the command failed, timed out, or
        is not installed. Callers treat ``None`` as "no record", never as an
        error to raise.
    """
    try:
        result = subprocess.run(
            argv,
            capture_output=True,
            timeout=READ_TIMEOUT_S,
            cwd=str(cwd) if cwd else None,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0 or len(result.stdout) > MAX_EXPORT_BYTES:
        return None
    return result.stdout


def _run_to_file(argv: list[str], cwd: Path | None = None) -> bytes | None:
    """Run one read-only CLI command whose output may exceed what a pipe holds.

    ``capture_output`` is not safe for the session export. On this platform a
    pipe silently truncates a large document: a 2.8 MB export arrived as 262 KB
    of cut-off JSON under a zero exit code, so the failure looked like a parse
    error rather than a transport one. Redirecting to a real file has no such
    ceiling.

    Args:
        argv: The command, as an argument list.
        cwd: The working directory for the child.

    Returns:
        The file's bytes, or ``None`` when the command failed, timed out, is not
        installed, or wrote more than :data:`MAX_EXPORT_BYTES`.
    """
    with tempfile.TemporaryDirectory(prefix="glide-usage-") as scratch:
        target = Path(scratch) / "out.json"
        try:
            with target.open("wb") as handle:
                result = subprocess.run(
                    argv,
                    stdout=handle,
                    stderr=subprocess.DEVNULL,
                    timeout=READ_TIMEOUT_S,
                    cwd=str(cwd) if cwd else None,
                )
        except (OSError, subprocess.TimeoutExpired):
            return None
        if result.returncode != 0 or target.stat().st_size > MAX_EXPORT_BYTES:
            return None
        try:
            return target.read_bytes()
        except OSError:
            return None


def opencode_sessions(cwd: Path, since: float) -> list[str]:
    """List OpenCode session ids started in one directory after a moment.

    ``opencode session list`` is already scoped to the current project, so the
    directory filter is the CLI's own. The time filter is ours: it is what keeps
    a neighbouring session in the same project out of a step's record.

    Args:
        cwd: The directory the step ran in.
        since: Epoch seconds taken before the step started. Only sessions
            created at or after this moment are returned.

    Returns:
        Session ids, newest first. Empty when the CLI is unavailable or the
        output cannot be read.
    """
    raw = _run(
        ["opencode", "session", "list", "--format", "json", "--max-count", "50"],
        cwd=cwd,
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
        # The listing prints `created` as a flat millisecond field. Read the
        # nested spelling too, because the export document nests the same two
        # values under `time` and the two shapes are easy to confuse.
        created = record.get("created")
        if not created:
            created = as_mapping(record.get("time")).get("created")
        created_at = as_float(created) / 1000.0
        if session_id and created_at >= since:
            ids.append(session_id)
    return ids


def read_opencode(cwd: Path, since: float) -> Usage:
    """Read every call ``opencode`` made for one step.

    The newest session started after ``since`` is taken. A step resumes the same
    session across attempts, so an older matching session is not a neighbour but
    an earlier attempt of this same step, and its calls are already counted by
    the newest one.

    Args:
        cwd: The directory the step ran in.
        since: Epoch seconds taken before the step started.

    Returns:
        The calls, or an empty :class:`Usage` when none can be read.
    """
    for session_id in opencode_sessions(cwd, since):
        raw = _run_to_file(["opencode", "session", "export", session_id], cwd=cwd)
        if raw is None:
            continue
        try:
            payload: Any = json.loads(raw)
        except ValueError:
            continue
        usage = calls_from_export(payload)
        if usage.calls:
            return usage
    return Usage()


def _cmd_transcripts(cwd: Path, since: float) -> list[Path]:
    """List Command Code transcripts for one directory started after a moment.

    Args:
        cwd: The directory the step ran in.
        since: Epoch seconds taken before the step started.

    Returns:
        Transcript paths, newest first. Empty when the CLI has never run here.
    """
    root = Path.home() / CMD_TRANSCRIPTS / cmd_project_slug(cwd)
    if not root.is_dir():
        return []
    found = [path for path in root.glob("*.jsonl") if path.stat().st_mtime >= since]
    return sorted(found, key=lambda path: path.stat().st_mtime, reverse=True)


def read_cmd(cwd: Path, since: float) -> Usage:
    """Read every call Command Code made for one step.

    Command Code has no usage subcommand, so its JSONL transcript is the only
    source. Each assistant line carries a usage object; user lines and lines
    without one are skipped.

    Args:
        cwd: The directory the step ran in.
        since: Epoch seconds taken before the step started.

    Returns:
        The calls, or an empty :class:`Usage` when none can be read.
    """
    for path in _cmd_transcripts(cwd, since):
        calls: list[CallUsage] = []
        try:
            with path.open(encoding="utf-8", errors="ignore") as handle:
                for line in handle:
                    try:
                        decoded = json.loads(line)
                    except ValueError:
                        continue
                    row = as_mapping(decoded)
                    message = as_mapping(row.get("message"))
                    record = row.get("usage") or message.get("usage")
                    # The model sits beside the usage object on this line, not
                    # inside it, so it is read separately rather than trusting
                    # the usage object to carry a name it never had.
                    usage_row = as_mapping(record)
                    if not usage_row:
                        continue
                    model = row.get("model") or message.get("model")
                    if model and not usage_row.get("model"):
                        usage_row["model"] = model
                    calls.append(call_from_mapping(usage_row))
        except OSError:
            continue
        if calls:
            return Usage(tuple(calls))
    return Usage()


def read_usage(cli: str, cwd: Path, since: float | None = None) -> Usage:
    """Read what one step's harness spent, for whichever CLIs can report it.

    Args:
        cli: The CLI word.
        cwd: The directory the step ran in.
        since: Epoch seconds taken before the step started. Defaults to now,
            which is only correct when the step has already finished.

    Returns:
        The calls, or an empty :class:`Usage` when the CLI has no reader or the
        record cannot be read. Never raises: telemetry must not fail a step.
    """
    moment = time.time() if since is None else since
    if cli == "opencode":
        return read_opencode(cwd, moment)
    if cli == "cmd":
        return read_cmd(cwd, moment)
    return Usage()


def home_transcripts_dir() -> Path:
    """Return where Command Code keeps transcripts, for an operator to inspect.

    Returns:
        The directory path.
    """
    return Path("~").expanduser() / CMD_TRANSCRIPTS


__all__ = [
    "MAX_EXPORT_BYTES",
    "READ_TIMEOUT_S",
    "READABLE_CLIS",
    "cmd_project_slug",
    "opencode_sessions",
    "read_cmd",
    "read_opencode",
    "read_usage",
]
