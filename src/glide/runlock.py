# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The run-directory lock: one live process per run directory.

A live run, a ``--mark-done`` recovery and a ledger migration write the run's
task, log, ledger and resume files. Two processes on one directory race on those
files, so each takes an exclusive advisory lock first. The lock belongs to an open
file descriptor, so the operating system releases it when the process exits,
including after a crash.
"""

from __future__ import annotations

import fcntl
import os
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

from glide.errors import Fail
from glide.makedir import make_dir
from glide.nofollow import nofollow
from glide.refusal import RefusedStart

LOCK_FILENAME = ".glide.lock"


class RunBusy(Fail):
    """Another live process holds the run directory."""


@contextmanager
def run_lock(run_dir: Path) -> Generator[None]:
    """Hold the run directory's exclusive lock for the life of the block.

    Args:
        run_dir: The run directory to lock. It is created when missing.

    Yields:
        Nothing, while the lock is held.

    Raises:
        RunBusy: Another process holds the lock.
        RefusedStart: The directory cannot be created, or the lock file cannot be
            opened, for example because it is a symbolic link.
    """
    path = run_dir / LOCK_FILENAME
    try:
        make_dir(run_dir)
        fd = nofollow(str(path), os.O_RDWR | os.O_CREAT)
    except OSError as err:
        raise RefusedStart(f"cannot open the run lock {path} ({err})") from err
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as err:
            raise RunBusy(
                f"run directory is held by another glide process: {run_dir}"
            ) from err
        yield
    finally:
        os.close(fd)


__all__ = ["LOCK_FILENAME", "RunBusy", "run_lock"]
