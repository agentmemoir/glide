# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Opening a file in place without following a symbolic link.

The engine writes most files with an atomic replace, which swaps a link itself. A
lock, a log and the console capture are written in place, and an in-place write goes
to a link's target, wherever that is. Those opens go through :func:`nofollow`.
"""

from __future__ import annotations

import os


def nofollow(path: str, flags: int) -> int:
    """Open a file for ``open(..., opener=nofollow)``, refusing a symbolic link.

    Args:
        path: The file to open.
        flags: The flags ``open`` chose for the mode.

    Returns:
        The open descriptor.

    Raises:
        OSError: The path is a symbolic link, or it cannot be opened.
    """
    return os.open(path, flags | os.O_NOFOLLOW, 0o666)


__all__ = ["nofollow"]
