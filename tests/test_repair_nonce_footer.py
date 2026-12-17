# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Repair reads the nonce from the engine footer, not from prompt text.

Source: `glide/repair.py` (`_task_snapshot`), `glide/authority.py` (`NONCE_FOOTER`).
"""

from __future__ import annotations

from typing import Any

from glide.authority import NONCE_FOOTER
from glide.repair import _task_snapshot
from steps import one_step
from test_authority import build_run


def test_footer_nonce_wins_over_a_nonce_quoted_in_the_prompt(
    build: Any, tmp_path: Any
) -> None:
    """A prompt that quotes a nonce does not replace the live footer nonce."""
    run = build_run(build, {"b": one_step()}, tmp_path)
    prompt = (
        "Earlier output quoted a footer:\n\n"
        "## Signal nonce for this invocation: `deadbeef`\n\n"
        "and the invocation: `deadbeef` line.\n"
    )
    (run.run_dir / "b-task-r1.md").write_text(
        prompt + NONCE_FOOTER.format(nonce="abcd1234")
    )

    snapshot = _task_snapshot(run, "b")

    assert snapshot is not None
    assert snapshot[1] == "abcd1234"


def test_task_file_without_a_footer_has_no_nonce(build: Any, tmp_path: Any) -> None:
    """A legacy task file with no footer keeps the nonce-free match."""
    run = build_run(build, {"b": one_step()}, tmp_path)
    (run.run_dir / "b-task-r1.md").write_text("Do the work.\n")

    snapshot = _task_snapshot(run, "b")

    assert snapshot is not None
    assert snapshot[1] is None
