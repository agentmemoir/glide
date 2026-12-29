# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Asking whether and which file a path names, when its folder may refuse to answer.

``Path.is_file`` raises on an unreadable folder up to Python 3.13 and answers
``False`` from 3.14, so on neither can a caller refuse the path by name.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path

from glide.errors import Fail


def _mode(path: Path, label: str) -> int | None:
    """Return the mode of what a path names, or ``None`` when nothing is there."""
    try:
        return path.stat().st_mode
    except (FileNotFoundError, NotADirectoryError, ValueError):
        return None
    except OSError as err:
        raise Fail(f"{label}: cannot examine {path} ({err})") from err


def exists(path: Path, label: str) -> bool:
    """Report whether a path names anything, without guessing.

    Args:
        path: The path to examine.
        label: What the path is, used in the error message.

    Returns:
        ``True`` when something is there.

    Raises:
        Fail: The path cannot be examined.
    """
    return _mode(path, label) is not None


def is_file(path: Path, label: str) -> bool:
    """Report whether a path names a regular file, without guessing.

    Args:
        path: The path to examine.
        label: What the path is, used in the error message.

    Returns:
        ``True`` for a regular file, ``False`` when nothing or something else is there.

    Raises:
        Fail: The path cannot be examined.
    """
    mode = _mode(path, label)
    return mode is not None and stat.S_ISREG(mode)


def file_key(run_dir: Path, rel: str) -> tuple[int, int] | str:
    """Return a key that is equal for every spelling of one file.

    Two path texts may name one file: through ``./``, ``..``, a link, or letter
    case on a filesystem that ignores it. A harness can make two paths one file, so
    only a caller that does less on a match may compare by this key.

    Args:
        run_dir: The run directory that ``rel`` starts from.
        rel: The path, as a pipeline or a ledger writes it.

    Returns:
        The device and inode of the file. Where nothing can be examined, the
        resolved path, so the check that reads the file reports the problem.
    """
    path = str(run_dir / rel)
    try:
        path = os.path.realpath(path)
        info = Path(path).stat()
    except (OSError, ValueError):
        return path
    return info.st_dev, info.st_ino


def refuse_nul_path(text: str, label: str) -> None:
    """Refuse a pipeline value that holds a NUL character.

    No file name or program argument can hold one, and the OS rejects it with a
    ``ValueError`` that names no key, so the pipeline must refuse it first.

    Args:
        text: The value, as the pipeline gave it.
        label: The key the value came from, for the message.

    Raises:
        Fail: The value holds a NUL character.
    """
    if "\0" in text:
        raise Fail(f"{label} holds a NUL character, which the OS rejects")


__all__ = ["exists", "file_key", "is_file", "refuse_nul_path"]
