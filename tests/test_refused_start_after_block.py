# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A start refused after a block keeps the blocked result.json, whichever check refuses it.

Source: `glide/runner_app.py` (`live`), `glide/refusal.py` (`refused_start`).
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from glide.cliparse import EXIT_CONFIG
from glide.errors import Fail
from glide.hooks import resolve_hooks
from glide.outcomerecord import RESULT_FILENAME
from glide.runner_app import execute
from steps import one_step
from test_markdone_record import _blocked_run


def _rerun() -> SimpleNamespace:
    """The arguments of a plain rerun of a blocked run."""
    return SimpleNamespace(fresh=False, customize_harness=False, resume=False)


def test_a_harness_plan_refusal_keeps_the_blocked_record(
    build: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A plan that cannot be decided on rerun is refused and leaves result.json as it was."""
    run = _blocked_run(build, tmp_path, monkeypatch, {"s": one_step()})
    before = (run.run_dir / RESULT_FILENAME).read_text()
    capsys.readouterr()  # drop the blocked run's own payload

    def refuse_plan(*_: Any, **__: Any) -> Any:
        raise Fail("plan: fix harnesses.json: no harness is installed for step s")

    monkeypatch.setattr("glide.runner_app.plan_harnesses", refuse_plan)

    assert execute(run, _rerun()) == EXIT_CONFIG
    assert (run.run_dir / RESULT_FILENAME).read_text() == before
    assert json.loads(capsys.readouterr().out)["state"] == "config_error"


def test_a_pre_run_refusal_keeps_the_blocked_record(
    build: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A refused pre_run hook stops the rerun, keeps result.json, and still names the hook."""
    run = _blocked_run(build, tmp_path, monkeypatch, {"s": one_step()})
    before = (run.run_dir / RESULT_FILENAME).read_text()
    capsys.readouterr()  # drop the blocked run's own payload
    run.hooks = resolve_hooks({"pre_run": ["false"]}, tmp_path / "absent.toml")

    assert execute(run, _rerun()) == EXIT_CONFIG
    assert (run.run_dir / RESULT_FILENAME).read_text() == before
    payload = json.loads(capsys.readouterr().out)
    assert payload["state"] == "config_error"
    assert payload["hook_point"] == "pre_run"
