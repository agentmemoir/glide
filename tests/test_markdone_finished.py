# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A command that fails on a finished run leaves the run's records as they were.

Sources: ``glide/recoverapp.py`` (``--mark-done`` is refused) and
``glide/outcomerecord.py`` (no ``failed`` record over a finished run).
Regression tests for glide issue #234.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from glide.cliparse import EXIT_CONFIG
from glide.runner_app import execute
from steps import one_step
from test_final_commit_crash import start, states

MARK_DONE = SimpleNamespace(mark_done=("s", "S_DONE"), force=False)
#: Refused for the missing ``--repin-reason``.
REPIN_HEAD = SimpleNamespace(repin_head=True, repin_reason="")


def _keep_resume(_run: object) -> None:
    """Stand in for the cleanup a process never reached."""


def _records(run: Any) -> dict[str, bytes]:
    """Return every file of the run directory with its content."""
    return {p.name: p.read_bytes() for p in run.run_dir.iterdir() if p.is_file()}


@pytest.mark.parametrize(
    ("args", "keeps_resume", "reason"),
    [
        (MARK_DONE, False, "already finished as completed"),
        (MARK_DONE, True, "already finished as completed"),
        (REPIN_HEAD, False, "--repin-reason is required"),
    ],
    ids=["mark-done", "mark-done-before-resume-was-cleared", "repin-head"],
)
def test_a_failed_command_leaves_a_finished_run_as_it_was(
    build: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    args: SimpleNamespace,
    keeps_resume: bool,
    reason: str,
) -> None:
    """The command is refused and no record changes."""
    with monkeypatch.context() as patch:
        if keeps_resume:  # the process ended between `run.json` and the cleanup
            patch.setattr("glide.runner_app.clear_resume", _keep_resume)
        run, _ = start(build, tmp_path, {"s": one_step()}, patch)
    assert states(run) == ("completed", "done")
    assert (run.run_dir / "resume.json").exists() is keeps_resume
    before = _records(run)
    capsys.readouterr()

    assert execute(run, args) == EXIT_CONFIG

    assert reason in capsys.readouterr().out
    assert _records(run) == before
