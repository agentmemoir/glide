# Copyright 2026 Agent Memoir Developers (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Durable harness rotation.

A stage that declares several harness ids rotates across them. The rotation
counter is what makes that round-robin span *executions* rather than restarting
at slot 0 every time.

The counter is durable, and that is the whole point, so it is **fail-closed** in
both directions:

* A missing file means "nothing recorded yet" and starts at zero.
* A file that is present but unreadable, unparseable, negative, or non-integer
  stops the run. Silently resetting to zero would repeat a model, and a model
  that changes without a record is exactly the confusion the rotation exists to
  prevent.
* A write failure fails the step's completion. Continuing without durable state
  would let the next run pick the same model again.

``bool`` is an ``int`` subclass in Python, so ``True`` would otherwise pass an
integer check and become the counter ``1``. Counts are checked against that
explicitly.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from glide.errors import Fail
from glide.jsonio import read_json, require_mapping, write_json_atomic

# Directory name for the engine's own cross-run state, inside the pipeline's
# declared state directory.
STATE_DIRNAME = "runs"
ROTATION_PREFIX = ".glide-rotation-"
ROTATION_SUFFIX = ".json"

_REPAIR = "repair it, or reset the rotation explicitly"


def state_dir(run_dir: Path, declared: str | None, repo: Path | None = None) -> Path:
    """Resolve where cross-run engine state lives for a run.

    A declared ``state_dir`` is a path like any other in a pipeline file, so it
    resolves against the repository root — the same working directory ``run_dir``
    resolves against. A bare relative path would otherwise land wherever the
    process happened to be, and two runs from different directories would then
    silently share one rotation file.

    Args:
        run_dir: The resolved run directory.
        declared: The pipeline's ``state_dir``, or ``None`` to use the run
            directory's parent.
        repo: The working directory, defaulting to the run directory's parent.

    Returns:
        The state directory. Nothing is created here.
    """
    if declared:
        path = Path(declared)
        base = Path(repo) if repo is not None else Path(run_dir).parent
        return path if path.is_absolute() else base / path
    return Path(run_dir).parent


def rotation_key_for(pipe_path: Path) -> str:
    """Namespace a rotation file by pipeline path, not just file stem.

    Two pipeline files that happen to share a stem in different directories are
    different workflows, and they must rotate independently. Hashing the full
    path keeps them apart.

    Args:
        pipe_path: The pipeline file.

    Returns:
        A key unique to that path.
    """
    stem = Path(pipe_path).stem
    digest = hashlib.sha1(str(pipe_path).encode()).hexdigest()[:8]
    return f"{stem}-{digest}"


def rotation_file(state: Path, key: str) -> Path:
    """Return the rotation file for one pipeline.

    Args:
        state: The state directory.
        key: The key from :func:`rotation_key_for`.

    Returns:
        The file path. Nothing is created here.
    """
    return Path(state) / f"{ROTATION_PREFIX}{key}{ROTATION_SUFFIX}"


def _validated_counts(data: object, name: str) -> dict[str, int]:
    """Coerce a decoded rotation record into validated counts.

    Args:
        data: The decoded JSON value.
        name: The file's name, for error messages.

    Returns:
        Step id to slots consumed.

    Raises:
        Fail: The record is not a mapping, or a count is not a real,
            non-negative integer.
    """
    record = require_mapping(
        data, "rotation", f"rotation: {name} is not a mapping ({_REPAIR})"
    )
    counts: dict[str, int] = {}
    for step_id, value in record.items():
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise Fail(
                f"rotation: {name} has an invalid count for {step_id!r} ({_REPAIR})"
            )
        counts[str(step_id)] = value
    return counts


def load_rotation(state: Path, key: str) -> dict[str, int]:
    """Read durable rotation counts, failing closed on anything unusable.

    Args:
        state: The state directory.
        key: The pipeline's rotation key.

    Returns:
        Step id to slots consumed; empty when nothing is recorded yet.

    Raises:
        Fail: The file is present but unreadable, unparseable, or holds a count
            that is not a real non-negative integer.
    """
    path = rotation_file(state, key)
    try:
        raw = path.read_text()
    except FileNotFoundError:
        return {}
    except OSError as err:
        raise Fail(f"rotation: {path.name} unreadable ({err}); {_REPAIR}") from err
    try:
        data = json.loads(raw)
    except ValueError as err:
        raise Fail(f"rotation: {path.name} does not parse ({err}); {_REPAIR}") from err
    return _validated_counts(data, path.name)


def save_rotation(state: Path, key: str, counts: dict[str, int]) -> None:
    """Write durable rotation counts.

    Args:
        state: The state directory.
        key: The pipeline's rotation key.
        counts: Step id to slots consumed.

    Raises:
        Fail: The record could not be written. The caller must treat this as a
            failed completion, never as a warning.
    """
    path = rotation_file(state, key)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        write_json_atomic(path, counts)
    except (Fail, OSError) as err:
        raise Fail(f"rotation: cannot write {path.name} ({err})") from err


def reset_rotation(state: Path, key: str) -> Path:
    """Delete a pipeline's rotation file so rotation restarts at slot 0.

    An explicit operator action, never an automatic consequence of a parse
    failure: resetting silently would repeat a model without a record.

    Args:
        state: The state directory.
        key: The pipeline's rotation key.

    Returns:
        The path that was removed, whether or not it existed.
    """
    path = rotation_file(state, key)
    path.unlink(missing_ok=True)
    return path


def merge_counts(base: dict[str, int], incoming: dict[str, Any]) -> dict[str, int]:
    """Max-merge two count mappings.

    Used on resume, where the durable file and the saved resume state can
    disagree. The larger count wins so a resumed run never *rewinds* rotation
    and re-picks a model the previous attempt already used.

    Args:
        base: The starting mapping.
        incoming: The mapping to merge in.

    Returns:
        A new mapping holding the per-step maximum.
    """
    merged = dict(base)
    for step_id, count in incoming.items():
        if not isinstance(count, int) or isinstance(count, bool) or count < 0:
            continue
        merged[step_id] = max(merged.get(step_id, 0), count)
    return merged


def read_counts(path: Path) -> dict[str, int]:
    """Read a rotation record from an explicit path, for a check or a report.

    Args:
        path: The rotation file.

    Returns:
        Step id to slots consumed.

    Raises:
        Fail: The file exists but is unusable.
    """
    data = read_json(path, absent_ok=False)
    return _validated_counts(data, path.name)


__all__ = [
    "ROTATION_PREFIX",
    "ROTATION_SUFFIX",
    "STATE_DIRNAME",
    "load_rotation",
    "merge_counts",
    "read_counts",
    "reset_rotation",
    "rotation_file",
    "rotation_key_for",
    "save_rotation",
    "state_dir",
]
