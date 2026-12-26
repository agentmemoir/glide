# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""``--from-step`` wins over a repair marker that names another step.

Sources: ``glide/recovery.py`` (``restore``) and ``glide/repair.py``
(``set_aside_marker``). Regression tests for glide issue #213.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from builders import ledger_of, resume_of, stub_invoke
from glide.errors import Fail
from glide.router import drive
from glide.runprep import load_resume
from test_resume_capped_repair import Crash, capped_run, crash, resumes
from test_resume_rerun_visit import CHAIN, _rerun_b_until

SET_ASIDE = "repair of step 'b' set aside, not recorded: --from-step names 'c'"


def _refuse(*_args: Any, **_kwargs: Any) -> Any:
    """Fail as a repair that cannot record its step does."""
    raise Fail("injected")


def _marker_for_b(
    build: Any,
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
    target: str = "glide.repair.mark_done",
    stop: Any = crash,
) -> Path:
    """Crash the rerun of `b` after its signal, then stop its repair at ``target``.

    Returns:
        The run directory: the run is at `b`, and so is the repair marker.
    """
    run_dir = _rerun_b_until(build, root, monkeypatch, "glide.router.commit")
    run = capped_run(build, root, CHAIN, 1)
    with monkeypatch.context() as patch:
        patch.setattr(target, stop)
        if stop is crash:
            with pytest.raises(Crash):
                drive(run, run.pipe, stub_invoke(), resume_of(run_dir))
        else:
            outcome = drive(run, run.pipe, stub_invoke(), resume_of(run_dir))
            assert outcome["state"] == "repair_pending"
    assert json.loads((run_dir / "repair.json").read_text())["step"] == "b"
    assert resume_of(run_dir)["current"] == "b"
    return run_dir


def _from_step_c(build: Any, root: Path, invoke: Any = None) -> tuple[str, list[str]]:
    """Resume with ``--from-step c``. Return the state and the steps that ran."""
    run = capped_run(build, root, CHAIN, 1)
    args = SimpleNamespace(resume=True, from_step="c", fresh=False)
    ran: list[str] = []
    answer = invoke or stub_invoke()

    def noted(*args: Any, **kwargs: Any) -> Any:
        """Note the step, then answer."""
        ran.append(str(kwargs.get("sid")))
        return answer(*args, **kwargs)

    outcome = drive(run, run.pipe, noted, load_resume(run, args))
    return str(outcome["state"]), ran


@pytest.mark.parametrize(
    "target, stop, status",
    [
        ("glide.repair.mark_done", crash, "pending"),
        ("glide.routelog.apply_pending", crash, "pending"),
        ("glide.repair.mark_done", _refuse, "failed"),
    ],
    ids=["before-journal", "after-journal", "failed"],
)
def test_the_named_step_runs_and_the_marker_is_set_aside(
    build: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    target: str,
    stop: Any,
    status: str,
) -> None:
    """Only `c` runs, and one line says that the repair of `b` was not recorded."""
    run_dir = _marker_for_b(build, tmp_path, monkeypatch, target, stop)
    assert json.loads((run_dir / "repair.json").read_text())["status"] == status
    log = (run_dir / "b-task-r2.log").read_bytes()
    capsys.readouterr()

    assert _from_step_c(build, tmp_path) == ("completed", ["c"])

    assert capsys.readouterr().err.count(SET_ASIDE) == 1
    assert not (run_dir / "repair.json").exists()
    assert (run_dir / "b-task-r2.log").read_bytes() == log
    assert ledger_of(run_dir)["steps"]["b"]["visits"] == 1


def test_a_crash_of_the_named_step_does_not_bring_the_marker_back(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The next plain resume stays at `c`."""
    _marker_for_b(build, tmp_path, monkeypatch)
    with pytest.raises(Crash):
        _from_step_c(build, tmp_path, crash)

    assert resumes(build, tmp_path, CHAIN, 1) == (["completed"], ["c"])


def test_a_stop_before_the_named_step_starts_loses_no_repair(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The run is still at `b`, so a plain resume repairs it without the marker."""
    run_dir = _marker_for_b(build, tmp_path, monkeypatch)
    with monkeypatch.context() as patch:
        patch.setattr("glide.router.render_task", crash)
        with pytest.raises(Crash):
            _from_step_c(build, tmp_path)
    assert not (run_dir / "repair.json").exists()

    states, ran = resumes(build, tmp_path, CHAIN, 1)

    assert (states, ran) == (["repair_pending", "completed"], ["c"])
    assert ledger_of(run_dir)["steps"]["b"]["visits"] == 2


def test_a_changed_task_file_does_not_keep_the_marker(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The run is already at `c`, and the resume takes the changed-input path."""
    marker = _marker_for_b(build, tmp_path, monkeypatch) / "repair.json"
    saved = marker.read_text()
    with pytest.raises(Crash):
        _from_step_c(build, tmp_path, crash)
    marker.write_text(saved)
    task_file = marker.parent / resume_of(marker.parent)["task_file"]
    task_file.write_text("changed\n")

    assert _from_step_c(build, tmp_path) == ("completed", ["c"])
    assert not marker.exists()


def test_a_marker_for_the_current_step_is_still_retried(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A plain resume repairs `b` from its evidence, then runs `c`."""
    run_dir = _marker_for_b(build, tmp_path, monkeypatch)

    states, ran = resumes(build, tmp_path, CHAIN, 1)

    assert (states, ran) == (["repair_pending", "completed"], ["c"])
    assert ledger_of(run_dir)["steps"]["b"]["visits"] == 2
