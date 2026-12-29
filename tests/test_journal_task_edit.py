# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""An edited task file never drops a crash journal the ledger holds.

Source: ``glide/recovery.py`` ``restore`` and ``glide/journalproof.py``. The ledger
records the task file as it is at completion, and `resume.json` as it was before the
visit. Regression tests for glide issue #265.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from builders import ledger_of, resume_of, stub_invoke
from conftest import stub_engine
from glide.cli import build_parser, build_run, main
from glide.cliparse import EXIT_OK
from glide.commit import read_pending
from glide.errors import Fail
from glide.router import drive
from steps import edge_step, one_step
from test_journal_in_ledger import Crash, _crash_before_resume

STEPS = {"b": edge_step(B_DONE="c"), "c": one_step()}


@pytest.fixture
def argv(build: Any, tmp_path: Path) -> list[str]:
    """Return the command line that runs `b`, then `c`."""
    pipe = build(STEPS, inputs={"run_number": 1})
    return ["run", "--pipeline", str(pipe), "--repo", str(tmp_path)]


@pytest.fixture
def ran(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Stub the harness, and return the steps it ran to a signal."""
    stub_engine(monkeypatch)
    steps: list[str] = []
    stub = stub_invoke()

    def invoke(*args: Any, **kwargs: Any) -> Any:
        """Note the step, then answer as the stub does."""
        steps.append(str(kwargs.get("sid")))
        return stub(*args, **kwargs)

    monkeypatch.setattr("glide.invoke.invoke", invoke)
    return steps


def _edit(task: Path) -> None:
    """Add one line to a task file."""
    task.write_bytes(task.read_bytes() + b"edited\n")


def _edit_during_the_visit(
    argv: list[str], run_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Edit the task file of `b` in its harness, and crash before `resume.json`."""
    stub = stub_invoke()

    def invoke(harness: str, task: Path, log: Path, **kwargs: Any) -> Any:
        """Edit the task file, then signal."""
        _edit(task)
        return stub(harness, task, log, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr("glide.invoke.invoke", invoke)
        _crash_before_resume(monkeypatch, lambda: main(argv))


def _edit_before_mark_done(
    argv: list[str], run_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Stop `b` in its harness, edit its task file, and crash `--mark-done`."""

    def invoke(_harness: str, _task: Path, log: Path, **_kwargs: Any) -> Any:
        """Stop with a run log that holds no signal."""
        log.write_text("work\n")
        raise Crash

    with monkeypatch.context() as patch:
        patch.setattr("glide.invoke.invoke", invoke)
        with pytest.raises(Crash):
            main(argv)
    _edit(run_dir / "b-task-r1.md")
    _crash_before_resume(
        monkeypatch, lambda: main([*argv, "--mark-done", "b", "B_DONE"])
    )


@pytest.mark.parametrize("record", [_edit_during_the_visit, _edit_before_mark_done])
def test_a_completion_on_an_edited_task_file_is_kept(
    argv: list[str],
    ran: list[str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    record: Any,
) -> None:
    """The ledger holds the edited task file, so only `c` runs."""
    run_dir = tmp_path / "run"
    record(argv, run_dir, monkeypatch)
    recorded = ledger_of(run_dir)["steps"]["b"]

    assert main([*argv, "--resume"]) == EXIT_OK

    assert ran == ["c"]
    assert ledger_of(run_dir)["steps"]["b"] == recorded
    assert read_pending(run_dir) is None


@pytest.mark.parametrize("marked", [False, True], ids=["signal", "mark-done"])
def test_a_refused_resume_keeps_the_journal(
    argv: list[str],
    ran: list[str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    marked: bool,
) -> None:
    """The run goes on once the task file is the one the ledger records.

    A signal records the file `resume.json` names, which is edited afterwards.
    `--mark-done` records an edited file, and the earlier one is put back.
    """
    run_dir = tmp_path / "run"
    task = run_dir / "b-task-r1.md"
    if marked:
        _edit_before_mark_done(argv, run_dir, monkeypatch)
        recorded = task.read_bytes()
        task.write_bytes(recorded.removesuffix(b"edited\n"))
    else:
        _crash_before_resume(monkeypatch, lambda: main(argv))
        recorded = task.read_bytes()
        _edit(task)
        ran.clear()
    run = build_run(build_parser().parse_args(argv))
    assert run is not None

    # `load_resume` refuses this too, so call the router to reach `restore`.
    with pytest.raises(Fail, match="changed since completion"):
        drive(run, run.pipe, stub_invoke(), resume_of(run_dir))

    assert read_pending(run_dir) is not None
    task.write_bytes(recorded)
    assert main([*argv, "--resume"]) == EXIT_OK
    assert ran == ["c"]
