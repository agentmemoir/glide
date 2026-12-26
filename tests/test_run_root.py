# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A run folder outside the repository needs ``--run-root``, and stays inside it.

Sources: ``glide/rundir.py``, ``glide/rotation.py``, ``glide/cli.py``. Issue #240: a
run can work in a linked worktree and keep its run folder in the main checkout.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from builders import (
    HARNESS_A,
    HARNESS_B,
    ledger_of,
    resume_of,
    stub_invoke,
    write_stage,
)
from conftest import stub_engine
from glide.cli import build_parser, build_run, main
from glide.cliparse import EXIT_CONFIG, EXIT_OK, EXIT_TERMINAL
from glide.rotation import load_rotation, rotation_file, rotation_key_for
from steps import edge_step, one_step


@pytest.fixture(autouse=True)
def seen(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Stub the harness, so a missing refusal starts no CLI."""
    return stub_engine(monkeypatch)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """Return the repository, which holds one input file."""
    path = tmp_path / "work" / "repo"
    path.mkdir(parents=True)
    (path / "task.md").write_text("the task")
    return path


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """Return the folder that ``--run-root`` names, beside the repository."""
    path = tmp_path / "main"
    path.mkdir()
    return path


def pipeline(
    build: Any, run_dir: str = "runs/one", state: str | None = "state"
) -> Path:
    """Build a one-step pipeline with two harnesses, so a run saves its rotation."""
    path: Path = build(
        {"s": one_step()},
        run_dir=run_dir,
        inputs={"task": {"type": "path", "default": "task.md"}},
        extra=f"state_dir: {state!r}\n" if state else "",
    )
    write_stage(
        path.parent / "stages",
        "s.md",
        harnesses=[HARNESS_A, HARNESS_B],
        placeholders=["X"],
    )
    return path


def glide(pipe: Path, repo: Path, root: Path | str | None, *flags: str) -> int:
    """Run the pipeline against the repository, with or without a run root."""
    argv = ["run", "--pipeline", str(pipe), "--repo", str(repo), *flags]
    return main(argv if root is None else [*argv, "--run-root", str(root)])


def tree(path: Path) -> set[str]:
    """Return every path below a folder."""
    return {found.relative_to(path).as_posix() for found in path.rglob("*")}


def refusal(capsys: pytest.CaptureFixture[str]) -> str:
    """Require the config-error payload, and return its message."""
    payload = json.loads(capsys.readouterr().out)
    assert payload["state"] == "config_error"
    return str(payload["error"])


@pytest.mark.parametrize("state", ["state", None])
def test_the_run_is_kept_under_the_run_root(
    build: Any, repo: Path, root: Path, state: str | None
) -> None:
    """Run files and rotation go to DIR; the input is still read in the repository."""
    pipe = pipeline(build, state=state)
    assert glide(pipe, repo, root) == EXIT_OK
    assert "s" in ledger_of(root / "runs" / "one")["steps"]
    kept = root / (state or "runs")
    assert load_rotation(kept, rotation_key_for(pipe.resolve())) == {"s": 1}
    assert tree(repo) == {"task.md"}


def test_the_stages_and_git_keep_the_repository(
    build: Any, repo: Path, root: Path
) -> None:
    """The run's working folder is not moved by the flag."""
    argv = ["--pipeline", str(pipeline(build)), "--repo", str(repo)]
    args = build_parser().parse_args(["run", *argv, "--run-root", str(root)])
    run = build_run(args)
    assert run is not None
    assert run.repo == repo.resolve()
    assert run.run_dir == root.resolve() / "runs" / "one"


def test_a_relative_run_root_is_taken_from_the_current_directory(
    build: Any, repo: Path, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The flag reads a relative folder as ``--repo`` does."""
    monkeypatch.chdir(root.parent)
    assert glide(pipeline(build), repo, root.name) == EXIT_OK
    assert (root / "runs" / "one" / "run.json").is_file()


@pytest.mark.parametrize("linked", [False, True])
def test_without_the_flag_the_same_layout_is_refused(
    build: Any,
    repo: Path,
    root: Path,
    capsys: pytest.CaptureFixture[str],
    linked: bool,
) -> None:
    """A run folder in the main checkout, named by path or by a link in the repository."""
    if linked:
        (repo / "runs").symlink_to(root)
    pipe = pipeline(build, "runs/one" if linked else f"{root}/one")
    before = tree(repo.parent)
    assert glide(pipe, repo, None) == EXIT_CONFIG
    assert "must resolve inside the repository" in refusal(capsys)
    assert tree(repo.parent) == before
    assert tree(root) == set()


@pytest.mark.parametrize("key", ["run_dir", "state_dir"])
@pytest.mark.parametrize("way", ["../out", "a/../../out", "absolute", "link/x"])
def test_a_folder_that_leaves_the_run_root_is_refused(
    build: Any,
    repo: Path,
    root: Path,
    capsys: pytest.CaptureFixture[str],
    key: str,
    way: str,
) -> None:
    """Both folders are judged after links are followed, and nothing is created."""
    out = root.parent / "out"
    out.mkdir()
    (root / "link").symlink_to(out)
    place = str(out) if way == "absolute" else way
    pipe = pipeline(build, place) if key == "run_dir" else pipeline(build, state=place)
    assert glide(pipe, repo, root) == EXIT_CONFIG
    message = refusal(capsys)
    assert key in message
    assert "must resolve inside --run-root" in message
    assert (tree(out), tree(root), tree(repo)) == (set(), {"link"}, {"task.md"})


@pytest.mark.parametrize("key", ["run_dir", "state_dir"])
@pytest.mark.parametrize("place", [".git", ".git/x", "alias/x"])
def test_a_git_folder_under_the_run_root_is_refused(
    build: Any,
    repo: Path,
    root: Path,
    capsys: pytest.CaptureFixture[str],
    key: str,
    place: str,
) -> None:
    """Git's own files are not a place for a run, by name or by link."""
    (root / ".git").mkdir()
    (root / "alias").symlink_to(".git")
    pipe = pipeline(build, place) if key == "run_dir" else pipeline(build, state=place)
    assert glide(pipe, repo, root) == EXIT_CONFIG
    assert f"{key} must not be a .git directory" in refusal(capsys)
    assert tree(root) == {".git", "alias"}


@pytest.mark.parametrize("name", ["", "missing", "file", ".git", ".git/deep", "alias"])
def test_an_unusable_run_root_is_refused(
    build: Any,
    repo: Path,
    root: Path,
    capsys: pytest.CaptureFixture[str],
    name: str,
) -> None:
    """An absent folder is not created, and git's own folder is never a run root."""
    (root / ".git" / "deep").mkdir(parents=True)
    (root / "alias").symlink_to(".git/deep")
    (root / "file").write_text("")
    before = tree(root)
    given = str(root / name) if name else ""
    assert glide(pipeline(build), repo, given) == EXIT_CONFIG
    assert "--run-root must" in refusal(capsys)
    assert tree(root) == before


@pytest.mark.parametrize("place", [".", "work", "work/repo"])
def test_the_run_folder_never_holds_the_repository(
    build: Any, repo: Path, capsys: pytest.CaptureFixture[str], place: str
) -> None:
    """``--fresh`` moves the whole run folder, so a run root above the repository is safe."""
    (repo / "run.json").write_text("{}")
    top = repo.parent.parent
    assert glide(pipeline(build, place), repo, top, "--fresh") == EXIT_CONFIG
    assert "run_dir" in refusal(capsys)
    assert tree(top / "work") == {"repo", "repo/task.md", "repo/run.json"}


@pytest.mark.parametrize("kind", ["directory", "file"])
def test_a_git_checkout_is_never_the_run_folder(
    build: Any, repo: Path, root: Path, capsys: pytest.CaptureFixture[str], kind: str
) -> None:
    """``--fresh`` would move a whole checkout, even one that holds a run file."""
    checkout = root / "other"
    checkout.mkdir()
    if kind == "file":
        (checkout / ".git").write_text("gitdir: elsewhere")
    else:
        (checkout / ".git").mkdir()
    (checkout / "run.json").write_text("{}")
    before = tree(root)
    assert glide(pipeline(build, "other"), repo, root, "--fresh") == EXIT_CONFIG
    assert "must not be a git checkout" in refusal(capsys)
    assert tree(root) == before


@pytest.mark.parametrize("place", ["work/repo", "work"])
def test_another_spelling_of_the_repository_is_refused(
    build: Any,
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    place: str,
) -> None:
    """The folders are compared as files, so a second path to one is no way in."""
    top = repo.parent.parent
    alias = top / "alias"
    alias.mkdir()
    same = Path.samefile

    def one_folder(first: Path, second: Path) -> bool:
        """Answer as a case-insensitive file system does for ``alias``."""
        return same(top / place if first == alias else first, second)

    monkeypatch.setattr(Path, "samefile", one_folder)
    assert glide(pipeline(build, "alias"), repo, top) == EXIT_CONFIG
    assert "must not hold the repository" in refusal(capsys)
    assert tree(alias) == set()


@pytest.mark.parametrize("target", ["run_root", "run_dir"])
def test_a_folder_that_cannot_be_examined_is_a_config_error(
    build: Any,
    repo: Path,
    root: Path,
    capsys: pytest.CaptureFixture[str],
    target: str,
) -> None:
    """A permission error ends as a payload, not as a traceback."""
    locked = root / "locked"
    (locked / "inner").mkdir(parents=True)
    under_root = target == "run_dir"
    pipe = pipeline(build, "locked/inner" if under_root else "runs/one")
    locked.chmod(0)
    try:
        code = glide(pipe, repo, root if under_root else locked / "inner")
    finally:
        locked.chmod(0o700)
    assert code == EXIT_CONFIG
    message = refusal(capsys)
    assert ("run directory" if under_root else "--run-root") in message


def test_fresh_keeps_files_that_no_glide_run_wrote(
    build: Any, repo: Path, root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The refusal under a run root is the one the repository has."""
    run_dir = root / "runs" / "one"
    run_dir.mkdir(parents=True)
    (run_dir / "main.py").write_text("keep me")
    assert glide(pipeline(build), repo, root, "--fresh") == EXIT_CONFIG
    assert "no glide run wrote them" in refusal(capsys)
    assert tree(root) == {"runs", "runs/one", "runs/one/main.py"}


def test_every_recovery_command_uses_the_run_root(
    build: Any, repo: Path, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each command finds the run under DIR and writes nothing in the repository."""
    pipe: Path = build(
        {"s": edge_step(S_DONE="t"), "t": one_step()},
        run_dir="runs/one",
        inputs={"n": 1},
    )
    run_dir = root / "runs" / "one"
    # The stub sends no signal for t, so the run stops there and can be resumed.
    monkeypatch.setattr("glide.invoke.invoke", stub_invoke(missing_signal_steps=["t"]))
    asked: list[Path] = []

    def head(where: Path) -> str:
        asked.append(where)
        return "a" * 40

    monkeypatch.setattr("glide.headpin.git_head", head)
    assert glide(pipe, repo, root) != EXIT_OK
    assert resume_of(run_dir)["current"] == "t"
    assert glide(pipe, repo, root, "--audit-ledger") == EXIT_OK
    assert glide(pipe, repo, root, "--migrate-ledger") == EXIT_OK
    assert glide(pipe, repo, root, "--repin-head", "--repin-reason", "x") == EXIT_OK
    assert set(asked) == {repo.resolve()}
    # From here t signals that it is blocked, which ends a run without a config error.
    monkeypatch.setattr("glide.invoke.invoke", stub_invoke({"t": "T_BLOCKED"}))
    assert glide(pipe, repo, root, "--resume") == EXIT_TERMINAL
    assert glide(pipe, repo, root, "--from-step", "t") == EXIT_TERMINAL
    assert glide(pipe, repo, root, "--mark-done", "t", "T_DONE") == EXIT_OK
    assert "t" in ledger_of(run_dir)["steps"]
    rotation = rotation_file(root / "runs", rotation_key_for(pipe.resolve()))
    assert rotation.is_file()
    assert glide(pipe, repo, root, "--reset-rotation") == EXIT_OK
    assert not rotation.exists()
    assert glide(pipe, repo, root, "--fresh") == EXIT_TERMINAL
    assert list((root / "runs").glob("one.prev-*/ledger.json"))
    assert tree(repo) == {"task.md"}


def test_selftest_takes_the_flag_and_doctor_does_not(
    build: Any, repo: Path, root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Doctor has no run folder, so the flag there is a usage error, not a no-op."""
    argv = ["--pipeline", str(pipeline(build)), "--repo", str(repo)]
    assert main(["selftest", *argv, "--run-root", str(root / "gone")]) == EXIT_CONFIG
    assert "--run-root must be an existing folder" in refusal(capsys)
    with pytest.raises(SystemExit):
        main(["doctor", *argv, "--run-root", str(root)])
    assert "--run-root" in refusal(capsys)
