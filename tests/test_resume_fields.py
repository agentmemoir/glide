# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Resume fields follow the step they describe.

Sources: runprep.py (rebase_on_step) and recovery.py (restore). A rebase keeps
no predecessor or task hash from the step it left, and a proven completion
with no valid routing is refused rather than run again.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from builders import resume_of, stub_invoke
from glide.errors import Fail
from glide.jsonio import sha_file
from glide.router import drive
from glide.runprep import rebase_on_step
from test_audit_routing import _abc

Invoked = tuple[str, dict[str, Any]]


def _blocked_at_c(build: Any, tmp_path: Path) -> Any:
    run = _abc(build, tmp_path)
    assert drive(run, run.pipe, stub_invoke({"c": "C_BLOCKED"}))["state"] == ("blocked")
    return run


def test_rebase_to_an_unrouted_step_has_no_predecessor(
    build: Any, tmp_path: Path
) -> None:
    """Nothing routes to a, so the old predecessor b is not kept."""
    run = _blocked_at_c(build, tmp_path)
    resumed = resume_of(run.run_dir)
    assert resumed["prev_step"] == "b"
    rebase_on_step(run, resumed, "a")
    assert resumed.get("prev_step") is None


def test_rebase_drops_the_task_hash_of_the_step_left(
    build: Any, tmp_path: Path
) -> None:
    """The task file and hash describe c, so they must not guard a."""
    run = _blocked_at_c(build, tmp_path)
    resumed = resume_of(run.run_dir)
    # c was in flight when the snapshot was written, so it records its task.
    task = run.run_dir / "c-task-r1.md"
    resumed["task_file"] = task.name
    resumed["task_sha256"] = sha_file(task)
    rebase_on_step(run, resumed, "a")
    assert not resumed.get("task_sha256")
    assert not resumed.get("task_file")


def test_proven_completion_without_routing_is_not_run_again(
    build: Any, tmp_path: Path
) -> None:
    """A ledger entry that proves a completed but names no route is refused."""
    run = _blocked_at_c(build, tmp_path)
    ledger = json.loads((run.run_dir / "ledger.json").read_text())
    del ledger["steps"]["a"]["routed_to"]
    (run.run_dir / "ledger.json").write_text(json.dumps(ledger))

    task = run.run_dir / "a-task-r1.md"
    snapshot = resume_of(run.run_dir)
    snapshot["current"] = "a"
    snapshot["visits"] = {"a": 1}
    snapshot["events"] = []
    snapshot["prev_step"] = None
    snapshot["task_file"] = task.name
    snapshot["task_sha256"] = sha_file(task)
    (run.run_dir / "resume.json").write_text(json.dumps(snapshot))

    invoked: list[Any] = []
    base = stub_invoke({"a": "A_DONE", "b": "B_DONE", "c": "C_DONE"})

    def invoke(harness: str, task_path: Path, log_path: Path, **kw: Any) -> Invoked:
        invoked.append(kw.get("sid"))
        return base(harness, task_path, log_path, **kw)

    with pytest.raises(Fail):
        drive(run, run.pipe, invoke, resumed=resume_of(run.run_dir))
    assert "a" not in invoked
