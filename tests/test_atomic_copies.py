# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Snapshot copies and staged owner edits are written whole or not at all.

Sources: ledger.py (snapshot_before) and plankeep.py (preserve_owner_edit). A
truncated copy would be kept, because the copy is skipped once its target exists.
A copy that fails stops the step, so a later visit cannot take an edited source.
"""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from glide.errors import Fail
from glide.ledger import snapshot_before
from glide.plankeep import preserve_owner_edit, staged_path
from glide.planstore import driver_path, plan_path
from glide.router import drive
from steps import one_step
from test_authority import build_run
from test_repair import _forbid_harness


def _refuse_replace(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_args: object, **_kwargs: object) -> None:
        raise OSError("interrupted")

    monkeypatch.setattr(os, "replace", refuse)


def test_a_failed_snapshot_copy_leaves_no_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "a.txt").write_bytes(b"artifact bytes")
    run = SimpleNamespace(
        run_dir=tmp_path,
        steps={"s": {"snapshot": {"from": "a.txt", "to": "snap/a.txt"}}},
    )
    _refuse_replace(monkeypatch)
    with pytest.raises(Fail) as refused:
        snapshot_before(run, "s")
    assert str((tmp_path / "a.txt").resolve()) in str(refused.value)
    assert str(tmp_path.resolve() / "snap" / "a.txt") in str(refused.value)
    assert not (tmp_path / "snap" / "a.txt").exists()


def test_a_failed_snapshot_copy_stops_before_the_step_starts(
    build: Any, tmp_path: Path
) -> None:
    steps = {"s": one_step(snapshot={"from": "a.txt", "to": "snap/a.txt"})}
    run = build_run(build, steps, tmp_path)
    (run.run_dir / "a.txt").mkdir()  # unreadable as a file, so the copy fails

    with pytest.raises(Fail, match="cannot copy"):
        drive(run, run.pipe, _forbid_harness)

    assert not list(run.run_dir.glob("s-task-*"))


def test_a_failed_owner_edit_stage_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = plan_path(tmp_path)
    driver = driver_path(tmp_path)
    assert plan is not None and driver is not None
    plan.write_bytes(b'{"steps": {"s": {"harness": "owner-edit"}}}')
    driver.write_bytes(b'{"steps": {}}')
    _refuse_replace(monkeypatch)
    with pytest.raises(Fail):
        preserve_owner_edit(tmp_path, fresh=True)
    assert not staged_path(tmp_path).exists()
