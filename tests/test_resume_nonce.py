# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A resumed invocation's task file carries the nonce its signal must echo.

Source: `glide/router.py` (`frame_resume`), `glide/authority.py` (`NONCE_FOOTER`).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from glide.jsonio import sha_file
from glide.router import drive
from steps import one_step
from test_authority import build_run


def test_resume_file_carries_the_live_nonce(build: Any, tmp_path: Path) -> None:
    """The resume file the harness reads has the nonce of the invocation it resumes."""
    run = build_run(build, {"s": one_step(require_file="artifact.txt")}, tmp_path)
    task_file = run.run_dir / "s-task-r1.md"
    task_file.write_text("Original task instructions\n")
    (run.run_dir / "artifact.txt").write_text("partial output\n")
    snapshot: dict[str, Any] = {
        "current": "s",
        "outputs": {},
        "visits": {"s": 1},
        "harness_use": {"s": 0},
        "prev_step": None,
        "transcript": [],
        "events": [],
        "task_file": "s-task-r1.md",
        "task_sha256": sha_file(task_file),
    }
    (run.run_dir / "resume.json").write_text(json.dumps(snapshot))
    seen: dict[str, str] = {}

    def invoke(
        harness: str,
        task_path: Path,
        log_path: Path,
        *,
        nonce: str | None = None,
        **kwargs: Any,
    ) -> tuple[str, dict[str, Any]]:
        seen["nonce"] = str(nonce)
        seen["text"] = task_path.read_text()
        log_path.write_text(f"done\nS_DONE {nonce}\n")
        return f"done\nS_DONE {nonce}\n", {}

    outcome = drive(run, run.pipe, invoke, resumed=snapshot)
    assert outcome["state"] == "completed"
    assert seen["nonce"] in seen["text"]
