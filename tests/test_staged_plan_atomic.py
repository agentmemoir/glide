# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A staged harness map is restored whole or not at all.

Source: plankeep.py (restore_staged_plan, repair_staged_plan). A crash mid-write
must not leave a truncated harnesses.json that a later resume trusts.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from glide.errors import Fail
from glide.plankeep import repair_staged_plan, restore_staged_plan, staged_path
from glide.planstore import plan_path

GOOD = b'{"steps": {"s": {"harness": "opencode:alpha/model-one@high"}}}'


def _run_dir(tmp_path: Path) -> Path:
    run_dir = tmp_path / "rd"
    run_dir.mkdir()
    staged_path(run_dir).write_bytes(GOOD)
    return run_dir


def test_a_failed_replace_keeps_the_stage_and_writes_no_plan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The stage survives a failed restore, so nothing is lost."""
    run_dir = _run_dir(tmp_path)

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise OSError("interrupted")

    monkeypatch.setattr(os, "replace", refuse)
    with pytest.raises(Fail):
        restore_staged_plan(run_dir)
    assert staged_path(run_dir).read_bytes() == GOOD
    plan = plan_path(run_dir)
    assert plan is not None and not plan.exists()


def test_restore_writes_the_staged_bytes_and_unstages(tmp_path: Path) -> None:
    run_dir = _run_dir(tmp_path)
    restore_staged_plan(run_dir)
    plan = plan_path(run_dir)
    assert plan is not None and plan.read_bytes() == GOOD
    assert not staged_path(run_dir).exists()


def test_repair_prefers_a_valid_stage_over_an_unreadable_plan(
    tmp_path: Path,
) -> None:
    """A truncated map beside a valid stage is replaced by the stage."""
    run_dir = _run_dir(tmp_path)
    plan = plan_path(run_dir)
    assert plan is not None
    plan.write_bytes(b'{"steps": {"s": {"harn')
    assert repair_staged_plan(run_dir) == GOOD
    assert plan.read_bytes() == GOOD
    assert not staged_path(run_dir).exists()
