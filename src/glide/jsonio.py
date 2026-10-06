# Copyright 2026 Agent Memoir Developers (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Durable file writes and the path containment rule.

Two rules live here because every authority record depends on them:

* A JSON record is replaced atomically, so a crash never leaves a half-written
  file that later reads as valid-but-wrong.
* A path named by a state file is resolved and must stay inside the run
  directory. A ledger that points outside it is a tampered ledger, not a
  convenience.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import secrets
from pathlib import Path
from typing import Any, cast

from glide.errors import Fail


def sha_str(text: str) -> str:
    """Return the SHA-256 of a string, for content-identity pins.

    Args:
        text: The exact text to hash.

    Returns:
        The lowercase hex digest.
    """
    return hashlib.sha256(text.encode()).hexdigest()


def sha_file(path: Path) -> str:
    """Return the SHA-256 of a file's bytes.

    Args:
        path: The file to read.

    Returns:
        The lowercase hex digest.

    Raises:
        Fail: The file could not be read.
    """
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError as err:
        raise Fail(f"cannot read {path.name} for hashing ({err})") from err


def write_json_atomic(path: Path, value: object) -> None:
    """Replace a JSON record without ever leaving a half-written authority.

    The temporary name carries a random token so two processes writing the same
    record cannot collide on the scratch file.

    Args:
        path: The destination file.
        value: Any JSON-serialisable record.

    Raises:
        Fail: The record could not be serialised or written.
    """
    path = Path(path)
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(6)}.tmp")
    try:
        tmp.write_text(json.dumps(value, indent=2))
        tmp.replace(path)
    except (OSError, TypeError, ValueError) as err:
        raise Fail(f"cannot write {path.name}: {err}") from err
    finally:
        with contextlib.suppress(OSError):
            tmp.unlink()


def read_json(path: Path, *, absent_ok: bool = True) -> object | None:
    """Read a JSON record, failing closed on anything present but unusable.

    A *missing* file is a normal state and returns ``None`` when ``absent_ok``.
    A file that exists but cannot be read or parsed is an error: silently
    treating it as absent would drop a completion record that the engine is
    supposed to trust.

    Args:
        path: The file to read.
        absent_ok: Return ``None`` instead of raising when the file is missing.

    Returns:
        The decoded record, or ``None`` when absent.

    Raises:
        Fail: The file exists but is unreadable or does not parse.
    """
    try:
        raw = Path(path).read_text()
    except FileNotFoundError:
        if absent_ok:
            return None
        raise Fail(f"{Path(path).name} is missing") from None
    except OSError as err:
        raise Fail(f"{Path(path).name} unreadable ({err})") from None
    try:
        decoded: object = json.loads(raw)
    except ValueError as err:
        raise Fail(f"{Path(path).name} does not parse ({err})") from None
    return decoded


def require_mapping(value: object, label: str, complaint: str = "") -> dict[str, Any]:
    """Assert that a decoded record is a mapping.

    Args:
        value: The decoded JSON value.
        label: The record's name, used in the error message.
        complaint: The whole error message, for a caller whose existing wording
            must not change. Defaults to ``"<label> is not a mapping"``.

    Returns:
        The value as a dict.

    Raises:
        Fail: The value was not a mapping.
    """
    if not isinstance(value, dict):
        raise Fail(complaint or f"{label} is not a mapping")
    return cast("dict[str, Any]", value)


def require_names(value: object, label: str, complaint: str = "") -> list[str]:
    """Assert that a decoded value is a list of names.

    Args:
        value: The decoded JSON value.
        label: The field's name, used in the error message.
        complaint: The whole error message, for a caller whose existing wording
            must not change. Defaults to ``"<label> is not a list of names"``.

    Returns:
        The value as a list of strings.

    Raises:
        Fail: The value was not a list of strings.
    """
    if not isinstance(value, list):
        raise Fail(complaint or f"{label} is not a list of names")
    if not all(isinstance(name, str) for name in cast("list[object]", value)):
        raise Fail(complaint or f"{label} is not a list of names")
    return cast("list[str]", value)


def as_record(value: object, label: str) -> dict[str, Any] | None:
    """Narrow an optional field to a mapping.

    The counterpart to :func:`require_mapping`. A field that may legitimately be
    absent is a normal state and returns ``None``; a field that is present with
    the wrong shape is corruption and raises. Failing on the value but not on the
    absence is what keeps a missing optional field from being reported as a
    broken record.

    Args:
        value: The decoded JSON value.
        label: The field's name, used in the error message.

    Returns:
        The value as a mapping, or ``None`` when the field is absent.

    Raises:
        Fail: The field is present but is not a mapping.
    """
    if value is None:
        return None
    return require_mapping(value, label)


def as_records(value: object, label: str) -> list[dict[str, Any]] | None:
    """Narrow an optional field to a list of mappings.

    Args:
        value: The decoded JSON value.
        label: The field's name, used in the error message.

    Returns:
        The value as a list of mappings, or ``None`` when the field is absent.

    Raises:
        Fail: The field is present but is not a list of mappings.
    """
    if value is None:
        return None
    if not isinstance(value, list):
        raise Fail(f"{label} is not a list")
    return [
        require_mapping(item, f"{label} entry") for item in cast("list[object]", value)
    ]


def as_str(value: object, label: str, default: str = "") -> str:
    """Read an optional text field.

    A value that is not text is corruption rather than something to coerce: a
    number silently turned into text reaches a prompt as a string the format
    never allowed, and the mistake surfaces a step later.

    Args:
        value: The decoded JSON value.
        label: The field's name, used in the error message.
        default: What an absent field reads as.

    Returns:
        The field's text, or ``default`` when the field is absent.

    Raises:
        Fail: The field is present but is not text.
    """
    if value is None:
        return default
    if not isinstance(value, str):
        raise Fail(f"{label} is not text")
    return value


def as_int(value: object, label: str, default: int = 0) -> int:
    """Read an optional whole-number field.

    ``bool`` is rejected even though it is an ``int`` subclass: ``max_rounds:
    true`` is a mistake, and reading it as ``1`` would hide it.

    Args:
        value: The decoded JSON value.
        label: The field's name, used in the error message.
        default: What an absent field reads as.

    Returns:
        The field's value, or ``default`` when the field is absent.

    Raises:
        Fail: The field is present but is not a whole number.
    """
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        raise Fail(f"{label} is not a whole number")
    return value


def maybe_record(value: object) -> dict[str, Any] | None:
    """Narrow a value to a mapping, or ``None`` when it is not one.

    The one helper that does not raise. Use it only where a wrong shape is
    genuinely skipped rather than reported, such as an entry in a ledger this
    caller reads best-effort. Anywhere the caller is supposed to fail closed, use
    :func:`as_record` or :func:`require_mapping` instead.

    Args:
        value: The decoded JSON value.

    Returns:
        The value as a mapping, or ``None`` when it is not one.
    """
    return cast("dict[str, Any]", value) if isinstance(value, dict) else None


def nested_record(record: dict[str, Any], key: str, label: str) -> dict[str, Any]:
    """Read an optional nested mapping, reading an absent field as empty.

    Args:
        record: The parent record.
        key: The nested field's name.
        label: The field's name, used in the error message.

    Returns:
        The nested mapping, or an empty one when the field is absent.

    Raises:
        Fail: The field is present but is not a mapping.
    """
    return as_record(record.get(key), label) or {}


def run_relative_path(run_dir: Path, path: Path | str) -> str:
    """Return a run-dir-relative path, rejecting escapes and broken links.

    Resolution happens *before* the containment test, so a symlink pointing out
    of the run directory is caught rather than followed.

    Args:
        run_dir: The run directory that must contain the result.
        path: An absolute path, or one relative to ``run_dir``.

    Returns:
        The path relative to ``run_dir``, as a POSIX-style string.

    Raises:
        Fail: The path resolves outside ``run_dir``, or cannot be resolved.
    """
    root = Path(run_dir).resolve()
    candidate = Path(path)
    if not candidate.is_absolute():
        candidate = root / candidate
    try:
        return str(candidate.resolve().relative_to(root))
    except (OSError, ValueError, RuntimeError) as err:
        raise Fail(f"path escapes run directory: {path}") from err


def require_inside(run_dir: Path, path: Path | str, label: str) -> Path:
    """Resolve a state-file path and prove it stays inside the run directory.

    Args:
        run_dir: The run directory that must contain the result.
        path: An absolute path, or one relative to ``run_dir``.
        label: What the path is, used in the error message.

    Returns:
        The resolved absolute path.

    Raises:
        Fail: The path resolves outside ``run_dir``, or cannot be resolved.
    """
    root = Path(run_dir).resolve()
    candidate = Path(path)
    if not candidate.is_absolute():
        candidate = root / candidate
    try:
        resolved = candidate.resolve()
        resolved.relative_to(root)
    except (OSError, ValueError, RuntimeError) as err:
        raise Fail(f"{label} escapes the run directory") from err
    return resolved
