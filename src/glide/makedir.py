# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Creating a directory for a run or its state.

Every directory the engine creates goes through :func:`make_dir`, so all of them
get the same mode. :func:`glide.nofollow.nofollow` does the same for files.
"""

from __future__ import annotations

from pathlib import Path


def make_dir(path: Path, *, exist_ok: bool = True) -> None:
    """Create a directory and its missing parents, each with mode ``0700``.

    ``Path.mkdir(parents=True)`` gives the mode to the last directory only. A
    directory that is already there keeps the mode it has.

    Args:
        path: The absolute path of the directory.
        exist_ok: Accept a directory that is already there.

    Raises:
        OSError: A directory cannot be created.
    """
    if not path.parent.exists():
        make_dir(path.parent)
    path.mkdir(mode=0o700, exist_ok=exist_ok)


__all__ = ["make_dir"]
