# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A file in a folder that cannot be read ends the command with a config error.

Sources: ``glide/examine.py`` and its callers. Regression tests for glide issue #261:
``Path.is_file`` raised a traceback up to Python 3.13, and answers ``False`` from
3.14, which skipped a hook override without a word.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from builders import write_stage
from conftest import stub_engine
from glide.cli import main
from glide.cliparse import EXIT_CONFIG, EXIT_OK, EXIT_TERMINAL
from steps import one_step


@pytest.fixture(autouse=True)
def seen(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[str]:
    """Stub the harness, and keep the host's own hook override out of the run."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    return stub_engine(monkeypatch)


@pytest.fixture
def lock() -> Iterator[Callable[[Path], None]]:
    """Make folders unreadable, and give their mode back after the test."""
    locked: list[Path] = []

    def refuse(folder: Path) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        folder.chmod(0)
        locked.append(folder)

    yield refuse
    for folder in locked:
        folder.chmod(0o700)


def refusal(argv: list[str], capsys: pytest.CaptureFixture[str]) -> str:
    """Run the command, require the config-error contract, and return the message."""
    assert main(argv) == EXIT_CONFIG
    payload = json.loads(capsys.readouterr().out)
    assert payload["state"] == "config_error"
    return str(payload["error"])


def run(pipe: Path, *flags: str) -> list[str]:
    """Return the command that runs a built pipeline against its own tree."""
    repo = pipe.parent.parent
    return ["run", "--pipeline", str(pipe), "--repo", str(repo), *flags]


@pytest.mark.parametrize("flags", [(), ("--dry-run",)])
def test_an_unreadable_stage_folder(
    build: Any,
    lock: Callable[[Path], None],
    capsys: pytest.CaptureFixture[str],
    flags: tuple[str, ...],
) -> None:
    """The message names the step, and does not call the stage file missing."""
    pipe: Path = build({"s": one_step()}, inputs={"n": 1})
    lock(pipe.parent / "stages")

    error = refusal(run(pipe, *flags), capsys)

    assert "step s: stage file: cannot examine" in error


@pytest.mark.parametrize("place", ["flag", "default"])
def test_an_unreadable_hook_override(
    build: Any,
    tmp_path: Path,
    lock: Callable[[Path], None],
    capsys: pytest.CaptureFixture[str],
    seen: list[str],
    place: str,
) -> None:
    """An override that may hold a gate is never skipped."""
    pipe: Path = build({"s": one_step()}, inputs={"n": 1})
    folder = tmp_path / "config"
    lock(folder)
    flags = ["--hooks-override", str(folder / "hooks.toml")] if place == "flag" else []

    error = refusal(run(pipe, *flags), capsys)

    assert "hook override: cannot examine" in error
    assert seen == []


def test_an_unreadable_worker_folder(
    build: Any, lock: Callable[[Path], None], capsys: pytest.CaptureFixture[str]
) -> None:
    """``check-workers`` lists the worker as a problem."""
    pipe: Path = build({"s": one_step()}, inputs={"n": 1})
    stages = pipe.parent / "stages"
    write_stage(stages, "s.md", placeholders=["X"], workers=["../workers/w.md"])
    lock(pipe.parent / "workers")

    assert main(["check-workers", "--pipeline", str(pipe)]) == EXIT_TERMINAL

    report = json.loads(capsys.readouterr().out)
    assert "cannot examine" in report["errors"][0]


@pytest.mark.parametrize("resumed", [False, True])
def test_an_unreadable_required_artifact(
    build: Any,
    tmp_path: Path,
    lock: Callable[[Path], None],
    capsys: pytest.CaptureFixture[str],
    resumed: bool,
) -> None:
    """A run that routes, and a resume that assesses, both stop by name."""
    step = one_step(require_file="sub/out.md")
    pipe: Path = build({"s": step}, inputs={"n": 1})
    lock(tmp_path / "run" / "sub")
    flags: list[str] = []
    if resumed:
        (tmp_path / "run" / "resume.json").write_text('{"current": "s"}')
        (tmp_path / "run" / "harnesses.json").write_text('{"version": 1, "steps": {}}')
        flags = ["--resume"]

    error = refusal(run(pipe, *flags), capsys)

    assert "require_file: cannot examine" in error


def test_an_unreadable_pinned_artifact(
    build: Any,
    tmp_path: Path,
    lock: Callable[[Path], None],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A resume proves the ledger's artifacts before it assesses the step."""
    pipe: Path = build({"s": one_step(require_file="sub/out.md")}, inputs={"n": 1})
    folder = tmp_path / "run" / "sub"
    folder.mkdir(parents=True)
    (folder / "out.md").write_text("x")
    assert main(run(pipe)) == EXIT_OK
    capsys.readouterr()
    (tmp_path / "run" / "run.json").unlink()
    (tmp_path / "run" / "resume.json").write_text(
        '{"current": "s", "outputs": {"s": ""}}'
    )
    lock(folder)

    error = refusal(run(pipe, "--resume"), capsys)

    assert "ledger: step s artifact: cannot examine" in error


def test_selftest_of_an_unreadable_run_directory(
    build: Any,
    tmp_path: Path,
    lock: Callable[[Path], None],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``selftest`` takes no run lock, so it meets the folder first."""
    pipe: Path = build({"s": one_step()}, inputs={"n": 1})
    lock(tmp_path / "run")
    repo = pipe.parent.parent

    error = refusal(["selftest", "--pipeline", str(pipe), "--repo", str(repo)], capsys)

    assert "harness plan: cannot examine" in error
