# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Snapshot copies and staged owner edits are written whole or not at all.

Sources: ledger.py (snapshot_before) and plankeep.py (preserve_owner_edit). A
truncated copy would be kept, because the copy is skipped once its target exists.
"""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from glide.errors import Fail
from glide.ledger import snapshot_before
from glide.plankeep import preserve_owner_edit, staged_path
from glide.planstore import driver_path, plan_path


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
    snapshot_before(run, "s")
    assert not (tmp_path / "snap" / "a.txt").exists()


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
