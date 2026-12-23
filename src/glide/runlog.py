# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Reading a step's run log, and the console capture beside it.

Two rules live here.

**The run log is the record; the console capture is not.** A step keeps one
``<step>-task-r<N>.log`` per invocation, plus a ``.tui.log`` mirror of everything
the harness printed. Every search for "the" run log excludes the mirror, because
a mirror holds a partial, escape-laden, redrawn copy of the console and treating
it as the record would make a completion's provenance ambiguous.

**The operator gets the exact command, not a description of it.** When a step has
gone quiet with no signal, the recovery line names the precise ``printf`` to run.
An operator who has to work out the quoting themselves will get it wrong, and a
wrong signal line is worse than none.
"""

from __future__ import annotations

import os
from pathlib import Path

from glide.errors import Fail
from glide.signals import (
    SIGNAL_SCAN_LINES,
    find_console_signal,
    find_signal,
    tail_text,
)

# Only the tail of the console capture is scanned: the capture is unbounded and
# the signal can only be near its end.
TAIL_BYTES = 65536

# How much of the run log one poll reads. The agent decides how long the log gets
# and the scan needs only its last lines, so the whole file is read once, when the
# step ends, and never on a poll.
POLL_BYTES = 1024 * 1024

# The suffix that marks a console capture rather than a run log.
MIRROR_SUFFIX = ".tui.log"


def run_logs(run_dir: Path, step_id: str) -> list[Path]:
    """Return a step's run logs, oldest attempt first.

    Args:
        run_dir: The run directory.
        step_id: The step to list for.

    Returns:
        The run-log paths, excluding console captures.
    """
    logs = [
        path
        for path in Path(run_dir).glob(f"{step_id}-task-r*.log")
        if not path.name.endswith(MIRROR_SUFFIX)
    ]
    return sorted(logs, key=_attempt_number)


def latest_run_log(run_dir: Path, step_id: str) -> Path | None:
    """Return a step's most recent run log.

    Args:
        run_dir: The run directory.
        step_id: The step to look at.

    Returns:
        The newest run log, or ``None`` when the step has none.
    """
    logs = run_logs(run_dir, step_id)
    return logs[-1] if logs else None


def _attempt_number(path: Path) -> int:
    """Return the attempt number encoded in a run-log name.

    Args:
        path: The run-log path.

    Returns:
        The attempt number, or ``0`` when the name carries none.
    """
    stem = path.name[: -len(".log")] if path.name.endswith(".log") else path.stem
    _, _, tail = stem.rpartition("-task-r")
    try:
        return int(tail)
    except ValueError:
        return 0


def log_text(raw: bytes) -> str:
    """Decode run-log bytes, replacing anything that is not valid UTF-8.

    A run log is written by a language model, so it is untrusted input, and two
    things make an undecodable byte ordinary rather than exceptional. A harness
    can emit a byte on its own, and a log that is still being appended to can be
    read with a multi-byte character split across the read. Neither is a reason
    to stop: the engine's job is to watch the run, and a strict decode would kill
    the run over one stray byte in a file the agent cannot edit.

    Replacement cannot invent a completion. The signal grammar matches bare
    ASCII tokens, and the replacement character is not one, so a mangled byte can
    only ever hide a signal — which the stall watchdog already reports — and never
    route the pipeline on one.

    Args:
        raw: The run log's bytes.

    Returns:
        The decoded text, with undecodable bytes replaced.
    """
    return raw.decode("utf-8", errors="replace")


def read_state(log_path: Path) -> tuple[str, int]:
    """Read the end of the run log, and the log's size at that moment.

    The size and the text come from one open file, not from a second stat, so they
    can never describe different moments, which would make growth detection flap.
    The log is agent-written, so it is decoded lossily: one undecodable byte must
    not raise out of the forwarding loop and take the whole run down with it.

    Args:
        log_path: The step's run log.

    Returns:
        The whole lines in the last :data:`POLL_BYTES` of the log, and the size of
        the whole log in bytes, or ``-1`` when it does not exist yet.
    """
    try:
        with log_path.open("rb") as handle:
            size = handle.seek(0, os.SEEK_END)
            start = max(0, size - POLL_BYTES)
            handle.seek(start)
            raw = handle.read(size - start)
    except OSError:
        return "", -1
    if start:
        # The cut can fall inside a line, and the rest of that line could read as
        # a signal nobody wrote.
        raw = raw.partition(b"\n")[2]
    return log_text(raw), size


def file_size(path: Path) -> int:
    """Return a file's size, or ``-1`` when it does not exist.

    Args:
        path: The file to measure.

    Returns:
        The size in bytes, or ``-1``.
    """
    try:
        return path.stat().st_size
    except OSError:
        return -1


# What a step's recorded output holds after the log text when the signal was seen on
# the harness console only.
MIRROR_NOTE = (
    "\n[signal observed on the harness console, not in the run log: {signal}]\n"
    "Full console capture: {capture}\n"
)


def read_log(log_path: Path) -> str:
    """Read a run log, refusing one that is empty.

    An empty log is a failure, not an empty output. The step produced nothing
    observable, and routing on that would advance the pipeline with no evidence
    that the work happened.

    Args:
        log_path: The step's run log.

    Returns:
        The log text.

    Raises:
        Fail: The log is missing, unreadable, empty or whitespace only.
    """
    try:
        raw = Path(log_path).read_bytes()
    except OSError as err:
        raise Fail(f"run log missing or unreadable: {log_path} ({err})") from err
    text = log_text(raw)
    if not text.strip():
        raise Fail(f"run log empty: {log_path}")
    return text


def mirror_signal(
    log_text: str, tui_path: Path, when: list[str] | None, nonce: str | None
) -> str | None:
    """Find a completion signal that reached only the harness console.

    Args:
        log_text: The run log text.
        tui_path: The console capture.
        when: The step's routing map keys, or ``None`` for an end step.
        nonce: The per-invocation token, or ``None``.

    Returns:
        The signal found in the capture, or ``None`` when the run log already
        carried it. Returning ``None`` for the common case is deliberate: the
        caller annotates the output as mirror-sourced only when it must.
    """
    if find_signal(log_text, when, nonce) is not None:
        return None
    return find_console_signal(tail_text(str(tui_path), TAIL_BYTES), when, nonce)


__all__ = [
    "MIRROR_SUFFIX",
    "POLL_BYTES",
    "SIGNAL_SCAN_LINES",
    "TAIL_BYTES",
    "file_size",
    "latest_run_log",
    "MIRROR_NOTE",
    "log_text",
    "mirror_signal",
    "read_log",
    "read_state",
    "run_logs",
]
