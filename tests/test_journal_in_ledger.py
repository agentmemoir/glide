# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A crash after the ledger write, then a changed run log, can still be resumed.

Source: ``glide/journalproof.py``. The ledger entry is written before the resume
state. When the step's run log changes after that crash, the log no longer proves the
journal, but the ledger already holds the completion. Regression tests for glide
issue #214.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from builders import ledger_of, resume_of, stub_invoke
from glide.commit import read_pending
from glide.errors import Fail, HookFailure
from glide.hooks import resolve_hooks
from glide.jsonio import write_json_atomic
from glide.markdone import mark_done
from glide.router import drive
from glide.runprep import load_resume
from steps import edge_step, one_step
from test_authority import build_run

STEPS = {"a": edge_step(A_DONE="b", A_SKIP="c"), "b": one_step(), "c": one_step()}


class Crash(RuntimeError):
    """The process ended at the simulated boundary."""


def _crash_before_resume(monkeypatch: pytest.MonkeyPatch, action: Any) -> None:
    """Run ``action`` and stop it after the ledger write, before `resume.json`."""

    def write(path: Path, *args: Any, **kwargs: Any) -> None:
        """Write the journal, and stop at the resume state."""
        if path.name == "resume.json":
            raise Crash
        write_json_atomic(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr("glide.commit.write_json_atomic", write)
        with pytest.raises(Crash):
            action()


def _crashed(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, steps: dict[str, Any]
) -> Path:
    """Crash step `a` after its ledger write, then add one line to its run log."""
    run = build_run(build, steps, tmp_path)
    _crash_before_resume(monkeypatch, lambda: drive(run, run.pipe, stub_invoke()))
    run_dir = Path(run.run_dir)
    assert read_pending(run_dir) is not None
    assert "a" in ledger_of(run_dir)["steps"]
    assert resume_of(run_dir)["current"] == "a"
    with (run_dir / "a-task-r1.log").open("a") as log:
        log.write("one more line\n")
    return run_dir


def _resume(
    build: Any,
    tmp_path: Path,
    steps: dict[str, Any],
    from_step: str | None = None,
    hooks: dict[str, Any] | None = None,
) -> tuple[str, list[str]]:
    """Resume as the command line does. Return the state and the steps that ran."""
    run = build_run(build, steps, tmp_path)
    if hooks is not None:
        run.hooks = resolve_hooks(hooks, tmp_path / "absent.toml")
    args = SimpleNamespace(resume=True, from_step=from_step, fresh=False)
    ran: list[str] = []
    stub = stub_invoke()

    def invoke(*args: Any, **kwargs: Any) -> Any:
        """Note the step, then answer as the stub does."""
        ran.append(str(kwargs.get("sid")))
        return stub(*args, **kwargs)

    outcome = drive(run, run.pipe, invoke, load_resume(run, args))
    return str(outcome["state"]), ran


@pytest.mark.parametrize("from_step", [None, "a", "b"])
def test_a_journal_the_ledger_holds_is_applied(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, from_step: str | None
) -> None:
    """The completion of `a` is kept, and only `b` runs."""
    run_dir = _crashed(build, tmp_path, monkeypatch, STEPS)
    recorded = ledger_of(run_dir)["steps"]["a"]

    assert _resume(build, tmp_path, STEPS, from_step) == ("completed", ["b"])

    assert read_pending(run_dir) is None
    assert ledger_of(run_dir)["steps"]["a"] == recorded


def test_from_step_runs_the_named_step_after_the_journal(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The commit of `a` routes to `b`, but the named step `c` is the one that runs."""
    run_dir = _crashed(build, tmp_path, monkeypatch, STEPS)

    assert _resume(build, tmp_path, STEPS, "c") == ("completed", ["c"])

    assert read_pending(run_dir) is None
    assert set(ledger_of(run_dir)["steps"]) == {"a", "c"}
    assert resume_of(run_dir)["prev_step"] is None


def test_an_end_step_the_ledger_holds_finishes_the_run(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A terminal journal is applied too, and no harness runs."""
    steps = {"a": one_step()}
    _crashed(build, tmp_path, monkeypatch, steps)

    assert _resume(build, tmp_path, steps) == ("completed", [])


def test_a_crashed_mark_done_the_ledger_holds_is_applied(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The signal of `--mark-done` has no nonce, so only the ledger can prove it."""

    def no_signal(*_args: Any, **_kwargs: Any) -> Any:
        """Stop inside the harness, with a run log that holds no signal."""
        (tmp_path / "rd" / "a-task-r1.log").write_text("work\n")
        raise Crash

    run = build_run(build, STEPS, tmp_path)
    with pytest.raises(Crash):
        drive(run, run.pipe, no_signal)
    run = build_run(build, STEPS, tmp_path)
    _crash_before_resume(monkeypatch, lambda: mark_done(run, "a", "A_DONE"))

    assert _resume(build, tmp_path, STEPS) == ("completed", ["b"])


@pytest.mark.parametrize(
    ("target", "replayed"),
    [
        ("glide.routelog.note_completion", False),
        ("glide.commit.write_json_atomic", True),
        ("glide.routelog.clear_pending", True),
    ],
    ids=["before-ledger", "before-resume", "before-clear"],
)
def test_a_crashed_blocked_mark_done_can_be_resumed(
    build: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    target: str,
    replayed: bool,
) -> None:
    """A blocked end is no pipeline end, and its journal still resumes (#223)."""

    def no_signal(*_args: Any, **_kwargs: Any) -> Any:
        """Stop inside the harness, with a run log that holds no signal."""
        (tmp_path / "rd" / "a-task-r1.log").write_text("work\n")
        raise Crash

    def stop(*args: Any, **kwargs: Any) -> None:
        """Stop at the boundary; let the ledger reach the disk first."""
        if target.endswith("write_json_atomic") and args[0].name != "resume.json":
            write_json_atomic(*args, **kwargs)
            return
        raise Crash

    run = build_run(build, STEPS, tmp_path)
    with pytest.raises(Crash):
        drive(run, run.pipe, no_signal)
    run = build_run(build, STEPS, tmp_path)
    with monkeypatch.context() as patch:
        patch.setattr(target, stop)
        with pytest.raises(Crash):
            mark_done(run, "a", "A_BLOCKED reason")
    assert read_pending(Path(run.run_dir)) is not None

    if replayed:
        assert _resume(build, tmp_path, STEPS) == ("blocked", [])
        assert read_pending(Path(run.run_dir)) is None
    assert _resume(build, tmp_path, STEPS) == ("completed", ["a", "b"])
    assert read_pending(Path(run.run_dir)) is None


def test_a_blocked_end_resumes_only_at_its_own_step(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A blocked end resumes at the step that blocked, so a journal naming another is refused."""

    def no_signal(*_args: Any, **_kwargs: Any) -> Any:
        """Stop inside the harness, with a run log that holds no signal."""
        (tmp_path / "rd" / "a-task-r1.log").write_text("work\n")
        raise Crash

    run = build_run(build, STEPS, tmp_path)
    with pytest.raises(Crash):
        drive(run, run.pipe, no_signal)
    run = build_run(build, STEPS, tmp_path)
    _crash_before_resume(monkeypatch, lambda: mark_done(run, "a", "A_BLOCKED reason"))
    run_dir = Path(run.run_dir)
    assert "a" in ledger_of(run_dir)["steps"]
    path = run_dir / ".pending-commit.json"
    record = json.loads(path.read_text())
    assert record["resume_after"]["current"] == "a"
    moved = {**record, "resume_after": {**record["resume_after"], "current": "b"}}
    path.write_text(json.dumps(moved))

    with pytest.raises(Fail, match="resumes at 'b', not at its own step 'a'"):
        _resume(build, tmp_path, STEPS)
    assert read_pending(run_dir) is not None

    path.write_text(json.dumps(record))
    assert _resume(build, tmp_path, STEPS) == ("blocked", [])
    assert _resume(build, tmp_path, STEPS) == ("completed", ["a", "b"])


def test_a_refusing_hook_keeps_a_journal_the_ledger_holds(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The `post_step` hook gates this replay as it gates every other one."""
    run_dir = _crashed(build, tmp_path, monkeypatch, STEPS)

    with pytest.raises(HookFailure):
        _resume(build, tmp_path, STEPS, hooks={"post_step": ["false"]})

    assert read_pending(run_dir) is not None
    assert _resume(build, tmp_path, STEPS) == ("completed", ["b"])


@pytest.mark.parametrize(
    "fields",
    [
        {"output": "other work"},
        {"signal": "A_SKIP"},
        {"harness": "other"},
        {"task_file": "a-task-r9.md"},
        {"routed_to": "c"},
        {"resume_after": {"current": "c", "visits": {"a": 1}}},
        {"resume_after": {"current": "b", "visits": {"a": 7}}},
        {"kind": "terminal", "terminal_state": "completed"},
    ],
    ids=lambda fields: "-".join(fields),
)
def test_a_journal_that_differs_from_the_ledger_is_dropped(
    build: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    fields: dict[str, Any],
) -> None:
    """The ledger entry of `a` proves its own commit and no other."""
    run_dir = _crashed(build, tmp_path, monkeypatch, STEPS)
    path = run_dir / ".pending-commit.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), **fields}))
    recorded = ledger_of(run_dir)["steps"]

    run = build_run(build, STEPS, tmp_path)
    with pytest.raises(Fail, match="its output is gone"):
        drive(run, run.pipe, stub_invoke(), resume_of(run_dir))

    assert "dropped, not recorded" in capsys.readouterr().err
    assert read_pending(run_dir) is None
    assert ledger_of(run_dir)["steps"] == recorded


def test_a_journal_of_a_step_the_run_has_left_is_dropped(
    build: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A ledger entry does not let an old journal move the run back."""
    run_dir = _crashed(build, tmp_path, monkeypatch, STEPS)
    after = json.loads((run_dir / ".pending-commit.json").read_text())
    saved = {**after["resume_after"], "current": "c"}
    (run_dir / "resume.json").write_text(json.dumps(saved))

    assert _resume(build, tmp_path, STEPS) == ("completed", ["c"])

    assert "the run is at 'c'" in capsys.readouterr().err
    assert read_pending(run_dir) is None
