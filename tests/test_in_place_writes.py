# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A file the engine writes in the run directory stays in the run directory.

Source: `glide/nofollow.py`. An in-place write goes to a symbolic link's target, so a
lock, a log and the console capture are opened without following one, and a prompt
file replaces the link itself.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any

import pytest

from conftest import run_args, run_for, stub_engine
from glide import invoke, nofollow, nudge, ptyrun, ptysession, rotation
from glide.cliparse import EXIT_CONFIG, EXIT_OK
from glide.errors import Fail
from glide.markdone import append_signal
from glide.reminder import REMINDER_LOG_NAME
from glide.router import frame_resume
from glide.runlock import LOCK_FILENAME
from glide.runner_app import execute
from steps import one_step

KEPT = "kept as it was\n"

# An open that can write: a mode with `w`, `a`, `x` or `+`, a `write_text`, or a call
# that makes a file. An `fdopen` is left out, because its file is open already, and
# so is `mkstemp`, which gives a new file and mode 0600 by itself.
WRITES = re.compile(
    r"write_text\(|write_bytes\(|\.touch\(|shutil\.copy"
    r"|(?<!fd)open\([^)]*'[rb]*[wax+][^']*'|os\.O_(?:WRONLY|RDWR|CREAT)"
)

# A call that makes a directory.
MAKES_DIR = re.compile(r"\.mkdir\(|makedirs\(|mkdtemp\(|copytree\(")

# Checks that build their own scratch tree and never write in a run directory.
SELF_CHECKS = {"autoexit.py", "faketui.py", "fuzz.py", "fuzzgen.py", "nudgecheck.py"}


@pytest.fixture
def outside(tmp_path: Path) -> Path:
    """Return a file outside the run directory, with known content."""
    path = tmp_path / "outside.txt"
    path.write_text(KEPT)
    return path


def test_a_prompt_replaces_a_link(
    build: Any, outside: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The task file of a step lands in the run directory."""
    seen = stub_engine(monkeypatch)
    run = run_for(build({"s": one_step()}))
    task = run.run_dir / "s-task-r1.md"
    task.symlink_to(outside)
    assert execute(run, run_args()) == EXIT_OK
    assert seen
    assert outside.read_text() == KEPT
    assert not task.is_symlink()


def test_a_resume_prompt_replaces_a_link(build: Any, outside: Path) -> None:
    """The prompt of a repeated attempt lands in the run directory."""
    run = run_for(build({"s": one_step()}))
    (run.run_dir / "s-resume-r2.md").symlink_to(outside)
    path, _ = frame_resume(run, "s", "Do the work.", 2, True)
    assert outside.read_text() == KEPT
    assert path.read_text().endswith("Do the work.")


def test_a_linked_run_lock_stops_the_start(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    """The start is refused, and neither the target nor a record is written."""
    seen = stub_engine(monkeypatch)
    run = run_for(build({"s": one_step()}))
    target = tmp_path / "created"
    (run.run_dir / LOCK_FILENAME).symlink_to(target)
    assert execute(run, run_args()) == EXIT_CONFIG
    assert "cannot open the run lock" in capsys.readouterr().out
    assert not seen
    assert not target.exists()
    assert [path.name for path in run.run_dir.iterdir()] == [LOCK_FILENAME]


def test_a_linked_run_log_takes_no_operator_signal(
    tmp_path: Path, outside: Path
) -> None:
    """``--mark-done`` refuses to append through a link."""
    log = tmp_path / "s-task-r1.log"
    log.symlink_to(outside)
    with pytest.raises(Fail, match="cannot append"):
        append_signal(log, "S_DONE")
    assert outside.read_text() == KEPT


def test_a_linked_reminder_log_takes_no_line(tmp_path: Path, outside: Path) -> None:
    """The audit line is dropped, as for any reminder log that cannot be written."""
    (tmp_path / REMINDER_LOG_NAME).symlink_to(outside)
    nudge.record(tmp_path / "s-task-r1.log", "a line")
    assert outside.read_text() == KEPT


def test_a_linked_usage_file_is_unwritable(
    tmp_path: Path, outside: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The step's event says that its usage was not written."""

    class Usage:
        """A usage record with one call."""

        calls = ("call",)

    class Provider:
        """A provider that reads usage."""

        reads_usage = True

        def read_usage(self, *_args: object) -> Usage:
            """Return the record."""
            return Usage()

    def provider(_cli: str) -> Provider:
        return Provider()

    def line(_usage: object) -> str:
        return "{}"

    monkeypatch.setattr(invoke, "provider_for", provider)
    monkeypatch.setattr("glide.harness.usage.usage_line", line)
    (tmp_path / "s-usage-r1.jsonl").symlink_to(outside)
    recorded = invoke.record_usage(tmp_path, "s", 1, "cmd", tmp_path, 0.0)
    assert recorded == {"usage": "unwritable"}
    assert outside.read_text() == KEPT


def test_a_linked_console_capture_stops_the_step_before_the_spawn(
    tmp_path: Path, outside: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing starts when the capture cannot be written."""
    spawned: list[object] = []

    def spawn(*args: object) -> None:
        spawned.append(args)

    monkeypatch.setattr(ptyrun, "spawn", spawn)
    monkeypatch.setattr(ptyrun, "stdin_fd", lambda: 0)
    monkeypatch.setattr(ptyrun, "HAVE_PTY", True)
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("sys.stdout.isatty", lambda: True)
    log = tmp_path / "s-task-r1.log"
    ptysession.console_path(log).symlink_to(outside)
    with pytest.raises(Fail, match="console capture"):
        ptyrun.run_attached(["true"], log, None, None)
    assert not spawned
    assert outside.read_text() == KEPT


def test_a_linked_rotation_lock_stops_the_update(tmp_path: Path) -> None:
    """The rotation lock is in the state directory, and follows the same rule."""
    target = tmp_path / "created"
    lock = rotation.rotation_file(tmp_path, "rk").with_suffix(".lock")
    lock.symlink_to(target)
    with pytest.raises(Fail, match="cannot open"):
        rotation.update_rotation(tmp_path, "rk", {"s": 1}, {})
    assert not target.exists()


def _engine_lines() -> list[tuple[str, str]]:
    """Return the engine's code with one statement on each line, by file name.

    ``ast.unparse`` joins a call that the formatter split over several lines.
    """
    return [
        (path.name, line.strip())
        for path in Path(nofollow.__file__).parent.rglob("*.py")
        if path.name not in SELF_CHECKS
        for line in ast.unparse(ast.parse(path.read_text())).splitlines()
    ]


def test_every_write_in_place_is_guarded() -> None:
    """Every write goes through `nofollow`: no link is followed, and the mode is set."""
    found = [item for item in _engine_lines() if WRITES.search(item[1])]
    assert found
    assert not [item for item in found if "nofollow" not in item[1]]


def test_every_new_directory_goes_through_the_helper() -> None:
    """`make_dir` sets the mode of each directory, the missing parents included."""
    found = [item for item in _engine_lines() if MAKES_DIR.search(item[1])]
    assert {name for name, _ in found} == {"makedir.py"}
