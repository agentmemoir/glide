# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The helper that finds a temporary directory this host will execute.

Source: ``tests/exec_tempdir.py``. The point of the module is the three-way probe
result, so the tests pin its two failures apart: a directory the kernel refuses
to run a file in is not the same answer as a probe that could not be run at all.
Reading one as the other turns a skip into a false result, which is the bug this
helper exists to prevent.
"""

from __future__ import annotations

import errno
import shutil
import subprocess
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, cast

import pytest

import exec_tempdir
from exec_tempdir import can_execute, make_exec_dir, refuses_execution


def test_make_exec_dir_returns_a_directory_this_host_runs() -> None:
    """The helper finds somewhere to build a fixture, or this host cannot."""
    directory = make_exec_dir()
    assert directory, "this host has no directory that permits execution"
    try:
        assert can_execute(directory)
    finally:
        shutil.rmtree(directory, ignore_errors=True)


def test_make_exec_dir_rejects_an_unusable_candidate(tmp_path: Path) -> None:
    """A candidate the probe rejects is removed, and the search ends empty."""
    tried: list[str] = []

    def reject(directory: str) -> bool:
        tried.append(directory)
        return False

    assert make_exec_dir(probe=reject, parents=(str(tmp_path),)) == ""
    assert tried
    assert list(tmp_path.iterdir()) == []


def test_make_exec_dir_takes_the_first_usable_candidate(tmp_path: Path) -> None:
    """The first candidate that runs wins, and later ones are not tried."""
    first = tmp_path / "first"
    first.mkdir()
    seen: list[str] = []

    def usable(directory: str) -> bool:
        seen.append(directory)
        return Path(directory).parent == first

    chosen = make_exec_dir(probe=usable, parents=(str(first), str(tmp_path)))
    assert Path(chosen).parent.resolve() == first.resolve()
    assert len(seen) == 1


def test_a_directory_that_cannot_be_probed_is_not_a_refusal(tmp_path: Path) -> None:
    """A probe that was never written says nothing about execution."""
    missing = tmp_path / "absent"
    assert can_execute(str(missing)) is False
    assert refuses_execution(str(missing)) is False


def test_a_probe_the_kernel_refuses_is_a_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only a PermissionError from starting the probe counts as a refusal."""

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(exec_tempdir.subprocess, "run", refuse)
    assert can_execute(str(tmp_path)) is False
    assert refuses_execution(str(tmp_path)) is True


def test_a_probe_that_times_out_is_unprobed_not_a_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A timeout is a failure to find out, not proof the mount refuses."""

    def time_out(*_args: object, **_kwargs: object) -> None:
        raise subprocess.TimeoutExpired(cmd="probe", timeout=10)

    monkeypatch.setattr(exec_tempdir.subprocess, "run", time_out)
    assert can_execute(str(tmp_path)) is False
    assert refuses_execution(str(tmp_path)) is False


def _probe_after_barrier(barrier: threading.Barrier, directory: str) -> bool:
    """Start one probe once every caller has reached the barrier."""
    barrier.wait()
    return can_execute(directory)


def test_two_concurrent_probes_in_one_directory_both_run() -> None:
    """Concurrent probes in one executable directory all run and leave no file.

    A probe name shared by every caller lets one probe overwrite or delete the
    other while it starts, so a directory that runs files reads as one that does
    not. The directory comes from make_exec_dir, so the test also runs on a noexec
    temporary root: it probes a directory the helper proved executable.
    """
    directory = make_exec_dir()
    assert directory, "this host has no directory that permits execution"
    callers = 4
    barrier = threading.Barrier(callers, timeout=10)
    try:
        with ThreadPoolExecutor(max_workers=callers) as pool:
            for _ in range(10):
                futures = [
                    pool.submit(_probe_after_barrier, barrier, directory)
                    for _ in range(callers)
                ]
                assert [future.result() for future in futures] == [True] * callers
        assert list(Path(directory).iterdir()) == []
    finally:
        shutil.rmtree(directory, ignore_errors=True)


def test_a_probe_busy_during_a_concurrent_fork_is_started_again() -> None:
    """ETXTBSY from a concurrent fork is retried, so the probe still runs.

    Source: exec_tempdir._start, "another thread's fork still holds the probe open
    for writing". The first start is refused as busy, the second runs.
    """
    directory = make_exec_dir()
    assert directory, "this host has no directory that permits execution"
    # A cast, because pyright narrows a plain annotation back to the overloads.
    real_run = cast("Callable[..., subprocess.CompletedProcess[str]]", subprocess.run)
    starts: list[str] = []

    def busy_once(*args: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        starts.append("start")
        if len(starts) == 1:
            raise OSError(errno.ETXTBSY, "Text file busy")
        return real_run(*args, **kwargs)

    try:
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(exec_tempdir.subprocess, "run", busy_once)
            assert can_execute(directory) is True
        assert len(starts) == 2
    finally:
        shutil.rmtree(directory, ignore_errors=True)


def _no_pause(_seconds: float) -> None:
    """Stand in for time.sleep so the bounded retry does not wait."""


def test_a_probe_that_stays_busy_is_unprobed_and_bounded(tmp_path: Path) -> None:
    """A probe the kernel keeps reporting busy is given up, and is not a refusal."""
    starts: list[str] = []

    def always_busy(*_args: object, **_kwargs: object) -> None:
        starts.append("start")
        raise OSError(errno.ETXTBSY, "Text file busy")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(exec_tempdir.subprocess, "run", always_busy)
        patch.setattr(exec_tempdir.time, "sleep", _no_pause)
        assert can_execute(str(tmp_path)) is False
        assert refuses_execution(str(tmp_path)) is False
    assert len(starts) == 2 * exec_tempdir.ETXTBSY_ATTEMPTS
