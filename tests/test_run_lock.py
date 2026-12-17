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
from typing import Any

import pytest

from builders import stub_invoke
from glide.cli import main
from glide.cliparse import EXIT_CONFIG, EXIT_OK
from glide.runlock import LOCK_FILENAME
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


def test_a_finished_run_releases_its_lock(
    build: Any,
    tmp_path: Path,
    all_installed: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The lock lasts for one process: a later run on the same directory starts."""
    monkeypatch.setattr("glide.invoke.invoke", stub_invoke({"s": "S_DONE"}))
    pipe = build({"s": one_step()}, inputs={"run_number": 1})
    assert main(["run", "--pipeline", str(pipe), "--repo", str(tmp_path)]) == EXIT_OK
    probe = os.open(tmp_path / "run" / LOCK_FILENAME, os.O_RDWR)
    try:
        fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
    finally:
        os.close(probe)
