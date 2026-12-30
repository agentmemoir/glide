# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A resume written after a commit must not skip the next round of a loop.

Source: `glide/recovery.py` (`restore`, `already_completed`) and
`glide/routelog.py` (`commit`). The commit's resume state names the routed
step with the visit count of the round that just finished, and no task hash.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from builders import resume_of, stub_invoke
from glide import router
from glide.errors import Fail
from glide.router import drive
from test_authority import build_run


def test_a_crash_before_the_next_round_does_not_skip_it(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """After reviewer routes back to approver, a restart re-runs approver."""
    steps = {
        "approver": {
            "record_as": "A",
            "bindings": {"X": "work"},
            "max_rounds": 4,
            "on_exhausted": "rejected",
            "when": {"A_DONE": "reviewer"},
        },
        "reviewer": {
            "record_as": "R",
            "bindings": {"X": "work"},
            "max_rounds": 4,
            "on_exhausted": "rejected",
            "when": {"R_DONE": "approver"},
        },
    }
    run = build_run(build, steps, tmp_path, ends=["completed", "rejected"])
    base = stub_invoke({"approver": "A_DONE", "reviewer": "R_DONE"})
    calls: list[str] = []

    def invoke(
        harness: str,
        task_path: Path,
        log_path: Path,
        *,
        sid: str | None = None,
        nonce: str | None = None,
        **kwargs: Any,
    ) -> tuple[str, dict[str, Any]]:
        calls.append(str(sid))
        return base(harness, task_path, log_path, sid=sid, nonce=nonce, **kwargs)

    real_snapshot_before = router.snapshot_before
    seen: dict[str, int] = {"approver": 0}

    def interrupt_before_round_two(run_: Any, step_id: str) -> None:
        """Stop after reviewer's commit, before approver's second resume write."""
        if step_id == "approver":
            seen["approver"] += 1
            if seen["approver"] == 2:
                raise Fail("simulated interrupt before round two")
        real_snapshot_before(run_, step_id)

    monkeypatch.setattr(router, "snapshot_before", interrupt_before_round_two)
    with pytest.raises(Fail, match="simulated interrupt"):
        drive(run, run.pipe, invoke)
    assert resume_of(run.run_dir)["current"] == "approver"

    monkeypatch.setattr(router, "snapshot_before", real_snapshot_before)
    calls.clear()
    drive(run, run.pipe, invoke, resume_of(run.run_dir))

    assert calls[0] == "approver"
