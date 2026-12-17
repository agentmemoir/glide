# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A harness display-name edit does not make a completed step unresumable.

Source: `glide/authority.py` (`authoritative_attempt`).
"""

from __future__ import annotations

import json
from pathlib import Path

from glide.authority import authoritative_attempt
from test_authority import HARNESS_A, sha_str


def test_a_renamed_harness_keeps_its_completed_step_provable(tmp_path: Path) -> None:
    """The record names the harness id; a later display-name edit is not a conflict."""
    (tmp_path / "s-task-r1.md").write_text("x")
    (tmp_path / "ledger.json").write_text(
        json.dumps(
            {
                "order": ["s"],
                "steps": {
                    "s": {
                        "signal": "S_DONE",
                        "harness": HARNESS_A,
                        "agent": "Alpha",
                        "authoritative": True,
                        "task_file": "s-task-r1.md",
                        "task_sha256": sha_str("x"),
                    }
                },
            }
        )
    )
    attempt = authoritative_attempt(tmp_path, "s")
    assert attempt is not None
    assert attempt["harness"] == HARNESS_A
