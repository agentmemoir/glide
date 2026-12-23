# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A run directory belongs to glide, or it is new.

Source: ``glide/rundir.py``. Input values fill the ``run_dir`` template and
``--fresh`` moves the directory's files aside, so an input stays in its place in the
template, git's own directory is never used, and files that no glide run wrote are
never moved.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from conftest import run_args, run_for, stub_engine
from glide import runprep
from glide.cli import main
from glide.cliparse import EXIT_CONFIG, EXIT_OK
from glide.errors import Fail
from glide.rotation import state_dir
from glide.rundir import RUN_MARKERS, resolve_run_dir
from glide.runner_app import execute
from steps import one_step


def pipe_of(template: str) -> Any:
    """Return the two pipeline members the resolver reads."""

    def format_run_dir(inputs: dict[str, Any]) -> str:
        return template.format(**inputs)

    return SimpleNamespace(run_dir=template, format_run_dir=format_run_dir)


@pytest.fixture(autouse=True)
def _no_real_harness(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stub the harness for every test, so a missing refusal starts no CLI."""
    stub_engine(monkeypatch)


def start(build: Any, tmp_path: Path, name: str, *flags: str) -> int:
    """Start a run whose run directory is ``runs/<name>``."""
    pipe = build(
        {"s": one_step()},
        run_dir="runs/{name}",
        inputs={"name": {"type": "str"}, "run_number": 1},
    )
    argv = ["run", "--pipeline", str(pipe), "--repo", str(tmp_path)]
    return main([*argv, "--input", f"name={name}", *flags])


@pytest.mark.parametrize("name", ["../src", "a/../../src", "..", "/src", "x/.."])
def test_an_input_cannot_leave_its_place_in_run_dir(
    build: Any, tmp_path: Path, capsys: pytest.CaptureFixture[str], name: str
) -> None:
    """The error names the input, and nothing is created."""
    assert start(build, tmp_path, name) == EXIT_CONFIG
    assert "input 'name' is used in run_dir" in capsys.readouterr().out
    assert not (tmp_path / "runs").exists()
    assert not (tmp_path / "src").exists()


@pytest.mark.parametrize(
    ("template", "inputs"),
    [
        ("runs/.{name}", {"name": "./src"}),
        ("runs/{name}{more}", {"name": ".", "more": "."}),
    ],
)
def test_inputs_cannot_join_into_a_parent_segment(
    tmp_path: Path, template: str, inputs: dict[str, str]
) -> None:
    """Two pieces that are harmless alone are judged in the formatted path too."""
    with pytest.raises(Fail, match=r"add a '\.\.' segment"):
        resolve_run_dir(pipe_of(template), tmp_path, inputs)


@pytest.mark.parametrize("name", ["one", "a/b", "v1..2", "..x", "1"])
def test_an_ordinary_input_still_names_a_run_directory(
    tmp_path: Path, name: str
) -> None:
    """A nested name and a name that only contains dots are accepted (control case)."""
    got = resolve_run_dir(pipe_of("runs/{name}"), tmp_path, {"name": name})
    assert got == (tmp_path / "runs" / name).resolve()


@pytest.mark.parametrize("template", [".git", ".git/glide", ".GIT/x", "lib/.git/x"])
def test_a_git_directory_is_never_a_run_or_state_directory(
    tmp_path: Path, template: str
) -> None:
    """Git's own files are not a place for a run, at any depth."""
    with pytest.raises(Fail, match=r"run_dir must not be a \.git directory"):
        resolve_run_dir(pipe_of(template), tmp_path, {})
    with pytest.raises(Fail, match=r"state_dir must not be a \.git directory"):
        state_dir(tmp_path / "runs" / "one", template, tmp_path)
    with pytest.raises(Fail, match=r"state_dir must not be a \.git directory"):
        state_dir(tmp_path / "runs" / "one", str(tmp_path / template), tmp_path)


def test_a_link_into_a_git_directory_is_refused(tmp_path: Path) -> None:
    """The directory is judged after links are resolved, and before."""
    (tmp_path / ".git").mkdir()
    (tmp_path / "alias").symlink_to(".git")
    with pytest.raises(Fail, match=r"must not be a \.git directory"):
        resolve_run_dir(pipe_of("alias/x"), tmp_path, {})
    with pytest.raises(Fail, match=r"must not be a \.git directory"):
        state_dir(tmp_path / "runs" / "one", "alias", tmp_path)


def test_a_repository_below_a_git_directory_still_runs(tmp_path: Path) -> None:
    """A checkout may lie below another repository's git directory (control case)."""
    repo = tmp_path / ".git" / "checkout"
    repo.mkdir(parents=True)
    assert resolve_run_dir(pipe_of("runs/one"), repo.resolve(), {}).name == "one"
    assert state_dir(repo / "runs" / "one", "state", repo) == repo / "state"


def test_fresh_moves_no_file_that_glide_did_not_write(
    build: Any, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The refusal leaves the directory exactly as it was, with no lock beside it."""
    other = tmp_path / "runs" / "src"
    other.mkdir(parents=True)
    (other / "main.py").write_text("keep me")
    for flags in (["--fresh"], ["--fresh", "--dry-run"]):
        assert start(build, tmp_path, "src", *flags) == EXIT_CONFIG
        message = json.loads(capsys.readouterr().out)["error"]
        assert "no glide run wrote them; run without --fresh" in message
    assert [path.name for path in other.iterdir()] == ["main.py"]
    assert [path.name for path in other.parent.iterdir()] == ["src"]


@pytest.mark.parametrize(
    "names",
    [
        [],
        [".glide.lock", "result.json"],
        *([marker, "notes.md"] for marker in sorted(RUN_MARKERS)),
    ],
)
def test_fresh_accepts_a_new_or_a_glide_directory(
    tmp_path: Path, names: list[str]
) -> None:
    """One marker is enough, and glide's own start files are not foreign files."""
    run_dir = tmp_path / "runs"
    run_dir.mkdir()
    for name in names:
        (run_dir / name).write_text("{}")
    assert resolve_run_dir(pipe_of("runs"), tmp_path.resolve(), {}, True)
    assert resolve_run_dir(pipe_of("new"), tmp_path.resolve(), {}, True)


def test_a_prepared_directory_is_accepted_without_fresh(build: Any) -> None:
    """A driver may write its own files into the directory before the run starts."""
    run = run_for(build({"s": one_step()}))
    (run.run_dir / "reservation.json").write_text("{}")
    assert resolve_run_dir(pipe_of("rd"), run.run_dir.parent.resolve(), {})
    assert execute(run, run_args()) == EXIT_OK
    assert (run.run_dir / "reservation.json").read_text() == "{}"


def test_a_stopped_archive_can_be_started_over(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The markers move last, so the next --fresh still knows the directory."""
    run_dir = tmp_path / "rd"
    run_dir.mkdir()
    names = [*RUN_MARKERS, "s-task-r1.md", "a.txt", "z.txt"]
    for name in names:
        (run_dir / name).write_text("{}")
    moved: list[str] = []

    def stop_midway(source: str, target: str) -> None:
        if len(moved) == 3:
            raise OSError("disk full")
        moved.append(Path(source).name)
        Path(source).rename(target)

    monkeypatch.setattr("glide.runprep.shutil.move", stop_midway)
    run: Any = SimpleNamespace(run_dir=run_dir)
    with pytest.raises(OSError, match="disk full"):
        runprep.archive_fresh(run, fresh=True)
    assert not RUN_MARKERS & set(moved)
    assert resolve_run_dir(pipe_of("rd"), tmp_path.resolve(), {}, True)


def test_only_the_archive_moves_a_directory_entry() -> None:
    """No other code moves or removes a file it did not name itself."""
    source = Path(runprep.__file__).parent
    pattern = re.compile(
        r"shutil\.(move|rmtree)\(|\.rename\(|os\.(rename|removedirs)\("
    )
    users = {
        path.relative_to(source).as_posix()
        for path in source.rglob("*.py")
        if pattern.search(path.read_text(encoding="utf-8"))
    }
    assert users == {"runprep.py"}
