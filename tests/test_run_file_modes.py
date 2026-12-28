# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The modes of the directories and files the engine creates for a run.

Source: `glide/makedir.py`, `glide/nofollow.py`. Each test clears the umask, so a
mode that the engine did not ask for shows. `test_in_place_writes.py` holds the
check that every new writer goes through the two helpers.
"""

from __future__ import annotations

import os
from collections.abc import Generator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from conftest import run_args, stub_engine
from glide import nudge, ptyrun, ptysession
from glide.cliparse import EXIT_OK
from glide.errors import Fail
from glide.ledger import snapshot_before
from glide.makedir import make_dir
from glide.pipeline import load
from glide.plankeep import preserve_owner_edit, staged_path
from glide.planstore import PLAN_FILENAME
from glide.rotation import update_rotation
from glide.run import Run
from glide.runlock import LOCK_FILENAME, run_lock
from glide.runner_app import execute
from steps import one_step


@pytest.fixture(autouse=True)
def no_umask() -> Generator[None]:
    """Clear the umask, and put it back."""
    before = os.umask(0)
    yield
    os.umask(before)


def _mode(path: Path) -> int:
    """Return a path's permission bits."""
    return path.stat().st_mode & 0o777


def _wrong_modes(root: Path) -> dict[str, str]:
    """Return every path at or below a directory whose mode is not the default."""
    return {
        str(path.relative_to(root.parent)): oct(_mode(path))
        for path in (root, *root.rglob("*"))
        if _mode(path) != (0o700 if path.is_dir() else 0o600)
    }


def test_a_run_and_its_archive_get_the_default_modes(
    build: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A run, then ``--fresh``: the parents, the state and the archive included."""
    stub_engine(monkeypatch)
    pipeline = build({"s": one_step()})
    root = pipeline.parent
    made = root / "made"

    def run() -> Run:
        return Run(
            load(pipeline),
            root,
            {"run_number": 1},
            made / "deep" / "rd",
            made / "state",
            "rk",
        )

    assert execute(run(), run_args()) == EXIT_OK
    assert execute(run(), run_args(fresh=True)) == EXIT_OK
    assert [path for path in (made / "deep").iterdir() if ".prev-" in path.name]
    assert list((made / "state").rglob("*.lock"))
    # The stub agent wrote the run logs, with the umask that glide left as it was.
    wrong = _wrong_modes(made)
    assert {(Path(name).name, mode) for name, mode in wrong.items()} == {
        ("s-task-r1.log", "0o666")
    }


def test_the_files_beside_a_run_log_get_the_default_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The console capture, the reminder log and the activity marker."""

    def spawn(*_args: object) -> None:
        raise Fail("not started")

    monkeypatch.setattr(ptyrun, "spawn", spawn)
    monkeypatch.setattr(ptyrun, "stdin_fd", lambda: 0)
    monkeypatch.setattr(ptyrun, "HAVE_PTY", True)
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("sys.stdout.isatty", lambda: True)
    log = tmp_path / "s-task-r1.log"
    with pytest.raises(Fail, match="not started"):
        ptyrun.run_attached(["true"], log, None, None)
    nudge.record(log, "a line")
    nudge.touch_activity(log)
    names = [ptysession.console_path(log).name, nudge.REMINDER_LOG_NAME]
    for name in (*names, nudge.ACTIVITY_NAME):
        assert _mode(tmp_path / name) == 0o600, name


def test_a_snapshot_and_its_folder_get_the_default_modes(tmp_path: Path) -> None:
    """The copy does not take the mode of its source."""
    source = tmp_path / "a.txt"
    source.write_text("text")
    source.chmod(0o644)
    steps = {"s": {"snapshot": {"from": "a.txt", "to": "snap/deep/a.txt"}}}
    snapshot_before(SimpleNamespace(run_dir=tmp_path, steps=steps), "s")
    assert (tmp_path / "snap" / "deep" / "a.txt").is_file()
    assert _wrong_modes(tmp_path / "snap") == {}


def test_a_staged_harness_map_gets_the_default_mode(run_dir: Path) -> None:
    """The copy beside the run directory, which is outside the directory's mode."""
    (run_dir / PLAN_FILENAME).write_text("{}")
    assert preserve_owner_edit(run_dir, fresh=True) == b"{}"
    assert _mode(staged_path(run_dir)) == 0o600


def test_what_is_already_there_keeps_its_mode(tmp_path: Path) -> None:
    """A directory or a file that a driver prepared is not changed."""
    run_dir = tmp_path / "rd"
    run_dir.mkdir()
    run_dir.chmod(0o755)
    lock = run_dir / LOCK_FILENAME
    lock.touch()
    lock.chmod(0o644)
    with run_lock(run_dir):
        pass
    update_rotation(run_dir, "rk", {"s": 1}, {})
    make_dir(run_dir)
    assert _mode(run_dir) == 0o755
    assert _mode(lock) == 0o644
