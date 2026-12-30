# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A file of the run directory that cannot be examined stops the command by name.

Sources: ``glide/examine.py`` and its callers. Regression tests for glide issue #269:
``Path.is_file`` and ``Path.exists`` raised a traceback up to Python 3.13, and answer
``False`` from 3.14, which dropped pins and snapshots without a word.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from builders import HARNESS_A, stub_invoke
from conftest import stub_engine
from glide import runner_app
from glide.attach import run_plain
from glide.authority import NONCE_FOOTER, authoritative_attempt
from glide.cli import main
from glide.cliparse import EXIT_CONFIG
from glide.errors import Fail
from glide.headpin import repin_head
from glide.ledger import note_completion, snapshot_before, verify_ledger
from glide.markdone import mark_done
from glide.plankeep import repair_staged_plan
from glide.render import resume_frame
from glide.repair import repair_from_evidence
from glide.routelog import write_resume
from glide.router import drive
from glide.run import Run
from steps import edge_step, one_step
from test_authority import build_run

Lock = Callable[[str], Path]


@pytest.fixture
def lock(tmp_path: Path) -> Iterator[Lock]:
    """Put a run-directory name behind a folder that cannot be read.

    A name with a folder part locks that folder. A plain name becomes a link into a
    locked folder, as a state file at the top of the run directory can be.
    """
    locked: list[Path] = []
    run_dir = tmp_path / "rd"

    def refuse(name: str) -> Path:
        path = run_dir / name
        if path.parent == run_dir:
            folder = run_dir / "locked"
            folder.mkdir(parents=True, exist_ok=True)
            path.unlink(missing_ok=True)
            path.symlink_to(folder / name)
        else:
            folder = path.parent
            folder.mkdir(parents=True, exist_ok=True)
        if folder not in locked:
            folder.chmod(0)
            locked.append(folder)
        return path

    yield refuse
    for folder in locked:
        folder.chmod(0o700)


def _run(build: Any, tmp_path: Path, **step: Any) -> Run:
    """Return a one-step run whose run directory is ``tmp_path / "rd"``."""
    return build_run(build, {"s": one_step(**step)}, tmp_path)


def _completion(run: Run, **kwargs: Any) -> None:
    """Record step ``s`` as done."""
    note_completion(run, "s", "DONE", HARNESS_A, **kwargs)


@pytest.mark.parametrize(
    "step",
    [
        {"require_file": "sub/out.md"},
        {"snapshot": {"from": "plan.md", "to": "sub/before.md"}},
    ],
    ids=["require_file", "snapshot_to"],
)
def test_a_pin_is_never_left_out(
    build: Any, tmp_path: Path, lock: Lock, step: dict[str, Any]
) -> None:
    """A completion without its artifact pin would pass every later proof."""
    run = _run(build, tmp_path, **step)
    lock("sub/any")

    with pytest.raises(Fail, match="step s artifact: cannot examine"):
        _completion(run)

    assert not (run.run_dir / "ledger.json").exists()


@pytest.mark.parametrize("end", ["from", "to"])
def test_a_snapshot_is_never_skipped(
    build: Any, tmp_path: Path, lock: Lock, end: str
) -> None:
    """The step must not run without the copy its pipeline asks for."""
    names = {"from": "plan.md", "to": "before.md"}
    names[end] = f"sub/{names[end]}"
    run = _run(build, tmp_path, snapshot=names)
    (run.run_dir / "plan.md").write_text("first")
    lock(names[end])

    with pytest.raises(Fail, match=f"snapshot.{end}: cannot examine"):
        snapshot_before(run, "s")


def _attempt(run: Run) -> None:
    """Prove an entry whose task file is in a folder."""
    entry = {
        "authoritative": True,
        "signal": "DONE",
        "harness": HARNESS_A,
        "task_file": "sub/s-task-r1.md",
        "task_sha256": "0" * 64,
    }
    ledger = {"order": ["s"], "steps": {"s": entry}}
    (run.run_dir / "ledger.json").write_text(json.dumps(ledger))
    authoritative_attempt(run.run_dir, "s")


# (run-directory name that cannot be examined, the call that meets it, its label)
CALLS: list[tuple[str, Callable[[Run], object], str]] = [
    (
        "sub/t.md",
        lambda run: _completion(run, task_path=run.run_dir / "sub/t.md"),
        "completion task file",
    ),
    (
        "ledger.json",
        lambda run: verify_ledger(run, {}, may_unpin=None),
        "ledger",
    ),
    ("sub/s-task-r1.md", _attempt, "ledger task_file for 's'"),
    ("ledger.json", lambda run: repin_head(run, "merged"), "repin: ledger"),
    (
        "harnesses.json",
        lambda run: repair_staged_plan(run.run_dir),
        "harness plan",
    ),
    ("harnesses.json", lambda run: run.mark_plan_stat(), "harness plan"),
    ("harnesses.json", lambda run: run.refresh_plan("s"), "harness plan"),
    (
        "harnesses.json",
        lambda run: runner_app._check_resumed_map(run, {}, False),
        "harness plan",
    ),
    (
        "harnesses.json",
        lambda run: runner_app._plan_file_exists(run),
        "harness plan",
    ),
    (
        "sub/t.md",
        lambda run: write_resume(run, "s", [], [], task_file=run.run_dir / "sub/t.md"),
        "resume task_file",
    ),
    (
        "sub/run.log",
        lambda run: run_plain(
            [sys.executable, "-c", ""],
            run.run_dir / "sub/run.log",
            None,
            None,
            None,
            None,
        ),
        "run log",
    ),
]


@pytest.mark.parametrize(
    ("locked", "call", "label"),
    CALLS,
    ids=[
        "completion-task",
        "ledger",
        "ledger-task",
        "repin",
        "staged-plan",
        "plan-stat",
        "plan-refresh",
        "resumed-map",
        "plan-exists",
        "resume-task",
        "run-log",
    ],
)
def test_a_state_file_that_cannot_be_examined(
    build: Any,
    tmp_path: Path,
    lock: Lock,
    locked: str,
    call: Callable[[Run], object],
    label: str,
) -> None:
    """Each caller names the file, and does not read it as missing."""
    run = _run(build, tmp_path)
    lock(locked)

    with pytest.raises(Fail, match=f"{label}: cannot examine"):
        call(run)


def test_a_resume_preamble_with_an_unexaminable_artifact(
    build: Any, tmp_path: Path, lock: Lock
) -> None:
    """The agent is not told that a file is missing when nobody looked."""
    run = _run(build, tmp_path, require_file="sub/out.md")
    lock("sub/out.md")

    with pytest.raises(Fail, match="require_file: cannot examine"):
        resume_frame(run, "s")


def test_a_repair_with_an_unexaminable_artifact(
    build: Any, tmp_path: Path, lock: Lock
) -> None:
    """Automatic repair stops by name before it records anything."""
    run = build_run(
        build,
        {"s": {**edge_step(S_DONE="completed"), "require_file": "sub/out.md"}},
        tmp_path,
    )
    footer = NONCE_FOOTER.format(nonce="abcd1234")
    (run.run_dir / "s-task-r1.md").write_text("task\n" + footer)
    (run.run_dir / "s-task-r1.log").write_text("S_DONE abcd1234\n")
    lock("sub/out.md")

    with pytest.raises(Fail, match="required artifact: cannot examine"):
        repair_from_evidence(run, "s")


@pytest.mark.parametrize(
    ("name", "label"),
    [
        ("resume.json", "resume state"),
        ("s-task-r1.md", "task file"),
    ],
)
def test_mark_done_with_an_unexaminable_file(
    build: Any, tmp_path: Path, lock: Lock, name: str, label: str
) -> None:
    """``--mark-done`` appends no signal it cannot back with its files."""
    run = _run(build, tmp_path)
    (run.run_dir / "resume.json").write_text('{"current": "s"}')
    log = run.run_dir / "s-task-r1.log"
    log.write_text("work\n")
    lock(name)

    with pytest.raises(Fail, match=f"--mark-done: {label}: cannot examine"):
        mark_done(run, "s", "S_DONE")

    assert log.read_text() == "work\n"


def test_a_resume_does_not_clean_up_after_an_unexaminable_task_file(
    build: Any, tmp_path: Path, lock: Lock
) -> None:
    """Unexaminable is not abandoned: the step's files stay and nothing runs."""
    run = _run(build, tmp_path, require_file="out.md")
    (run.run_dir / "out.md").write_text("partial")
    lock("sub/t.md")
    resumed = {"current": "s", "task_file": "sub/t.md", "task_sha256": "0" * 64}

    with pytest.raises(Fail, match="resume task_file for 's': cannot examine"):
        drive(run, run.pipe, stub_invoke(), resumed=resumed)

    assert (run.run_dir / "out.md").read_text() == "partial"


@pytest.mark.parametrize(
    ("name", "label"),
    [("resume.json", "resume state"), ("run.json", "result marker")],
)
def test_a_start_with_an_unexaminable_marker(
    build: Any,
    tmp_path: Path,
    lock: Lock,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    label: str,
) -> None:
    """A finished or interrupted run is never read as a fresh one."""
    seen = stub_engine(monkeypatch)
    pipe: Path = build({"s": one_step()}, inputs={"n": 1})
    (tmp_path / "rd").mkdir(exist_ok=True)
    (tmp_path / "run").mkdir(exist_ok=True)
    folder = tmp_path / "locked"
    folder.mkdir()
    (tmp_path / "run" / name).symlink_to(folder / name)
    repo = pipe.parent.parent
    folder.chmod(0)
    try:
        assert main(["run", "--pipeline", str(pipe), "--repo", str(repo)]) == (
            EXIT_CONFIG
        )
    finally:
        folder.chmod(0o700)

    assert f"{label}: cannot examine" in json.loads(capsys.readouterr().out)["error"]
    assert seen == []


@pytest.mark.parametrize("kind", ["folder", "fifo"])
def test_selftest_of_a_harness_map_that_is_no_regular_file(
    build: Any, tmp_path: Path, capsys: pytest.CaptureFixture[str], kind: str
) -> None:
    """It is not "no saved plan", which would let the check pass."""
    pipe: Path = build({"s": one_step()}, inputs={"n": 1})
    plan = tmp_path / "run" / "harnesses.json"
    plan.parent.mkdir(exist_ok=True)
    if kind == "folder":
        plan.mkdir()
    else:
        os.mkfifo(plan)
    repo = pipe.parent.parent

    code = main(["selftest", "--pipeline", str(pipe), "--repo", str(repo)])

    assert code == EXIT_CONFIG
    error = json.loads(capsys.readouterr().out)["error"]
    assert "harness plan: not a regular file" in error
