# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Opening a file to write it: no symbolic link followed, and mode `0600` when new.

The engine writes most files with an atomic replace, which swaps a link itself. A
lock, a log and the console capture are written in place, and an in-place write goes
to a link's target, wherever that is. Those opens go through :func:`nofollow`, and so
does the temporary file of an atomic replace, so every new file gets the same mode.
"""

from __future__ import annotations

import os


def nofollow(path: str, flags: int) -> int:
    """Open a file for ``open(..., opener=nofollow)``, refusing a symbolic link.

    A new file gets mode ``0600``. A file that is already there keeps its mode.

    Args:
        path: The file to open.
        flags: The flags ``open`` chose for the mode.

    Returns:
        The open descriptor.

    Raises:
        OSError: The path is a symbolic link, or it cannot be opened.
    """
    return os.open(path, flags | os.O_NOFOLLOW, 0o600)


__all__ = ["nofollow"]
