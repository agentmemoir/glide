# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""`--mark-done` runs the lifecycle hooks a live run runs.

Source: `glide/recoverapp.py`, `glide/markdone.py`. A live run fires `post_step`
before a step is recorded, `post_run` on a finished state, and `on_blocked` on any
state that is not `completed`. `post_run` does not fire on a blocked state.

The hooks run `/bin/sh` with an argument list, not a script written into the
temporary directory, so the tests also pass on a host whose temporary storage
refuses execution.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from glide.cliparse import EXIT_OK, EXIT_TERMINAL
from glide.hooks import resolve_hooks
from glide.runner_app import recover
from steps import one_step
from test_markdone_record import _blocked_run, _mark_done


def _hooks(run: Any, tmp_path: Path, points: list[str], log: Path) -> None:
    """Declare one hook per point, each appending its point name to `log`.

    Args:
        run: The blocked run.
        tmp_path: The per-test temp directory.
        points: The lifecycle points to declare.
        log: The file the hooks append to.
    """
    declared: dict[str, list[str]] = {
        point: ["/bin/sh", "-c", f"echo {point} >> {log}"] for point in points
    }
    run.hooks = resolve_hooks(declared, tmp_path / "no-override.toml")


def test_mark_done_to_completed_runs_post_step_and_post_run(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A recovered completion fires `post_step` before recording, then `post_run`."""
    run = _blocked_run(build, tmp_path, monkeypatch, {"s": one_step()})
    log = tmp_path / "hooks.log"
    _hooks(run, tmp_path, ["post_step", "post_run", "on_blocked"], log)

    assert _mark_done(run) == EXIT_OK

    assert log.read_text().split() == ["post_step", "post_run"]


def test_mark_done_to_blocked_runs_post_step_and_on_blocked(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A recovered block fires `post_step` and `on_blocked`, but not `post_run`."""
    run = _blocked_run(build, tmp_path, monkeypatch, {"s": one_step()})
    log = tmp_path / "hooks.log"
    _hooks(run, tmp_path, ["post_step", "post_run", "on_blocked"], log)

    code = recover(run, SimpleNamespace(mark_done=("s", "S_BLOCKED"), force=False))

    assert code == EXIT_TERMINAL
    assert log.read_text().split() == ["post_step", "on_blocked"]
