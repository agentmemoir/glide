# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A run directory admits one live process at a time.

Source: ``glide/runlock.py``. Two processes that start on one run directory both
pass the finished-run guard, then write the same task, log, ledger and resume files.
"""

from __future__ import annotations

import fcntl
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from builders import stub_invoke
from glide.cli import main
from glide.cliparse import EXIT_CONFIG
from glide.runlock import LOCK_FILENAME, RunBusy, run_lock
from glide.runprep import archive_fresh
from steps import one_step


def test_a_second_process_is_refused_while_the_run_is_held(
    build: Any,
    tmp_path: Path,
    all_installed: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: Any,
) -> None:
    """A run another process holds stops at once, with no harness started."""
    invoked: list[str] = []
    real = stub_invoke({"s": "S_DONE"})

    def recording(harness: str, *args: Any, **kwargs: Any) -> Any:
        invoked.append(harness)
        return real(harness, *args, **kwargs)

    monkeypatch.setattr("glide.invoke.invoke", recording)
    pipe = build({"s": one_step()}, inputs={"run_number": 1})
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    holder = os.open(run_dir / LOCK_FILENAME, os.O_RDWR | os.O_CREAT, 0o644)
    fcntl.flock(holder, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        code = main(["run", "--pipeline", str(pipe), "--repo", str(tmp_path)])
    finally:
        os.close(holder)
    assert code == EXIT_CONFIG
    assert "another glide process" in capsys.readouterr().out
    assert invoked == []
    assert not (run_dir / "ledger.json").exists()


def test_the_lock_is_released_when_its_block_ends(tmp_path: Path) -> None:
    """A finished run's lock is released, so a later run on the directory can start.

    This takes the lock directly: a full run would need a harness CLI that can
    execute, which the noexec CI job does not provide.
    """
    with run_lock(tmp_path / "run"):
        pass
    probe = os.open(tmp_path / "run" / LOCK_FILENAME, os.O_RDWR)
    try:
        fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
    finally:
        os.close(probe)


def test_a_fresh_archive_keeps_the_run_directory_locked(tmp_path: Path) -> None:
    """`--fresh` archives the run's files but not its lock, so a second process is refused.

    Before the fix the archive moved the whole directory, lock file included. The
    holder kept the moved inode, and a second process locked a new file.
    """
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "ledger.json").write_text("{}")
    run: Any = SimpleNamespace(run_dir=run_dir)
    with run_lock(run_dir):
        archive_fresh(run, fresh=True)
        with pytest.raises(RunBusy), run_lock(run_dir):
            pass
