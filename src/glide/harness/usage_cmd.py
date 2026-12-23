# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Reading what a Command Code step spent, from its JSONL transcript.

Command Code keeps one directory per project under ``~/.commandcode/projects``,
named after the working directory. Each session is one ``<uuid>.jsonl`` file
plus a ``<uuid>.meta.json`` sidecar and a ``<uuid>.checkpoints.jsonl`` file
that carries no usage. Every transcript opens with a session header carrying
``cwd`` and ``timestamp``; usage objects sit beside the model on assistant
lines.

Identity is the session's display name when the engine launched it with one,
falling back to the header's working directory plus the moment the step began.
A resumed old session keeps its original header timestamp, so it never matches
a newer step's window even when its mtime does. Only the newest matching
transcript is read; an empty or unreadable newest match is an empty record,
never a neighbour's numbers.
"""

from __future__ import annotations

import datetime
import json
import re
from pathlib import Path

from glide.harness.usage import (
    CallUsage,
    Usage,
    as_mapping,
    call_from_mapping,
)

# Where Command Code keeps its transcripts, relative to the home directory.
# The project slug derivation is reproduced by ``cmd_project_slug`` rather than
# trusted as a documented contract, because it is inferred from directory names.
CMD_TRANSCRIPTS = Path(".commandcode") / "projects"


def cmd_project_slug(cwd: Path) -> str:
    """Return the transcript directory name for one working directory.

    Command Code groups transcripts under a project slug and does not publish
    the derivation, so it was recovered by reading the slug against the ``cwd``
    header every transcript carries. Across every transcript on the machine that
    was read from, one rule matched all of them: resolve symlinks, lowercase
    the path, replace each run of characters that is not a letter or digit with
    a single dash, and trim the dashes. Case folding turns capitals into their
    lowercase letters; without folding a capital would become a dash instead.

    Symlinks are resolved first because the CLI writes under the real path:
    a temporary directory reached through a symlink still slugs under the
    resolved spelling.

    The rule is inferred, not contracted. A slug that does not resolve yields no
    usage record rather than an error, so a future change to the derivation
    degrades to "no record" instead of a wrong number.

    Args:
        cwd: The directory the session ran in.

    Returns:
        The slug directory name.
    """
    real = str(Path(cwd).resolve())
    return re.sub(r"[^a-z0-9]+", "-", real.lower()).strip("-")


def _same_dir(first: Path | str, second: Path) -> bool:
    """Whether two directory spellings name the same place."""
    try:
        if Path(first) == Path(second):
            return True
        return Path(first).resolve() == Path(second).resolve()
    except OSError:
        return False


def _parse_time(value: object) -> float | None:
    """Parse one header timestamp to epoch seconds, or return None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        if number >= 1e12:
            return number / 1000.0
        if number >= 0:
            return number
        return None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            moment = datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=datetime.UTC)
        return moment.timestamp()
    return None


def _header_cwd_and_time(path: Path) -> tuple[str | None, float | None]:
    """Read one transcript's session header cwd and timestamp."""
    try:
        with path.open(encoding="utf-8", errors="ignore") as handle:
            first = handle.readline()
    except OSError:
        return None, None
    if not first:
        return None, None
    try:
        decoded: object = json.loads(first)
    except (ValueError, RecursionError):
        return None, None
    header = as_mapping(decoded)
    cwd_value = header.get("cwd")
    cwd_text = cwd_value if isinstance(cwd_value, str) else None
    return cwd_text, _parse_time(header.get("timestamp"))


def _slug_dir(cwd: Path) -> Path | None:
    """Return the transcript directory for one working directory, if present."""
    root = Path.home() / CMD_TRANSCRIPTS / cmd_project_slug(cwd)
    try:
        if not root.is_dir():
            return None
    except OSError:
        return None
    return root


def _cmd_transcripts(cwd: Path, since: float) -> list[Path]:
    """List Command Code transcripts for one directory started after a moment.

    Checkpoint files are excluded explicitly: they share the ``*.jsonl``
    suffix but carry no usage today, and must never become a record if their
    shape changes. A candidate must have an mtime inside the window, a header
    cwd naming this step's directory, and a header timestamp inside the window
    when one parses. A resumed old session keeps its original header timestamp,
    so it never matches even when its mtime does.

    Args:
        cwd: The directory the step ran in.
        since: Epoch seconds taken before the step started.

    Returns:
        Transcript paths, newest first. Empty when the CLI has never run here.
    """
    root = _slug_dir(cwd)
    if root is None:
        return []
    candidates: list[tuple[float, Path]] = []
    try:
        entries = list(root.glob("*.jsonl"))
    except OSError:
        return []
    for path in entries:
        if path.name.endswith(".checkpoints.jsonl"):
            continue
        try:
            mtime = path.stat().st_mtime
        except OSError:
            continue
        if mtime < since:
            continue
        header_cwd, header_time = _header_cwd_and_time(path)
        if header_cwd is None or not _same_dir(header_cwd, cwd):
            continue
        if header_time is not None and header_time < since:
            continue
        candidates.append((mtime, path))
    candidates.sort(key=lambda item: item[0], reverse=True)
    return [path for _, path in candidates]


def _transcript_name(path: Path, limit: int = 20) -> str | None:
    """Read one transcript's display name from its session lines or sidecar."""
    try:
        with path.open(encoding="utf-8", errors="ignore") as handle:
            for _ in range(limit):
                line = handle.readline()
                if not line:
                    break
                try:
                    decoded: object = json.loads(line)
                except (ValueError, RecursionError):
                    continue
                row = as_mapping(decoded)
                name = row.get("name")
                if isinstance(name, str) and name:
                    return name
    except OSError:
        pass
    sidecar = path.with_name(path.stem + ".meta.json")
    try:
        raw = sidecar.read_text(encoding="utf-8")
    except OSError:
        return None
    try:
        meta: object = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    title = as_mapping(meta).get("title")
    return title if isinstance(title, str) and title else None


def _cmd_transcript_by_name(cwd: Path, session_name: str) -> Path | None:
    """Locate one transcript by the display name the engine launched it with.

    Args:
        cwd: The directory the step ran in.
        session_name: The ``-n`` value passed at launch.

    Returns:
        The newest transcript carrying that name, or ``None``.
    """
    root = _slug_dir(cwd)
    if root is None:
        return None
    try:
        entries = list(root.glob("*.jsonl"))
    except OSError:
        return None
    best: tuple[float, Path] | None = None
    for path in entries:
        if path.name.endswith(".checkpoints.jsonl"):
            continue
        if _transcript_name(path) != session_name:
            continue
        try:
            mtime = path.stat().st_mtime
        except OSError:
            continue
        if best is None or mtime > best[0]:
            best = (mtime, path)
    return best[1] if best else None


def _calls_from_transcript(path: Path) -> list[CallUsage]:
    """Read every usage object from one transcript file."""
    calls: list[CallUsage] = []
    try:
        handle = path.open(encoding="utf-8", errors="ignore")
    except OSError:
        return []
    with handle:
        for line in handle:
            try:
                decoded: object = json.loads(line)
            except (ValueError, RecursionError):
                continue
            row = as_mapping(decoded)
            message = as_mapping(row.get("message"))
            record = row.get("usage") or message.get("usage")
            usage_row = as_mapping(record)
            if not usage_row:
                continue
            model = row.get("model") or message.get("model")
            if model and not usage_row.get("model"):
                usage_row["model"] = model
            try:
                calls.append(call_from_mapping(usage_row))
            except Exception:  # noqa: BLE001 - one bad line is not a bad file
                continue
    return calls


def read_cmd(cwd: Path, since: float, session_name: str | None = None) -> Usage:
    """Read every call Command Code made for one step.

    When ``session_name`` names the transcript the engine launched with
    ``-n``, that transcript is the record: its whole file is this step's calls,
    because a labelled session is never resumed. Otherwise the newest transcript
    whose header cwd and timestamp fall inside the window is the record. Only
    one transcript is ever read; an empty or unreadable newest match is an empty
    record, never a neighbour's numbers.

    Args:
        cwd: The directory the step ran in.
        since: Epoch seconds taken before the step started.
        session_name: The display name passed at launch, when one was.

    Returns:
        The calls, or an empty :class:`Usage` when none can be read.
    """
    if session_name:
        exact = _cmd_transcript_by_name(cwd, session_name)
        if exact is not None:
            return Usage(tuple(_calls_from_transcript(exact)))
    matches = _cmd_transcripts(cwd, since)
    if not matches:
        return Usage()
    return Usage(tuple(_calls_from_transcript(matches[0])))


__all__ = [
    "CMD_TRANSCRIPTS",
    "_cmd_transcript_by_name",
    "_cmd_transcripts",
    "cmd_project_slug",
    "read_cmd",
]
