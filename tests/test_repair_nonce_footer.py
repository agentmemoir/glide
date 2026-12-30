# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Repair reads the nonce from the engine footer, not from prompt text.

Source: `glide/repair.py` (`task_snapshot`), `glide/authority.py` (`NONCE_FOOTER`).
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from builders import ledger_of, stub_invoke
from glide.authority import NONCE_FOOTER
from glide.repair import task_snapshot
from glide.router import drive
from steps import one_step
from test_authority import build_run
from test_repair import _snapshot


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

    snapshot = task_snapshot(run, "b")

    assert snapshot is not None
    assert snapshot[1] == "abcd1234"


def test_task_file_without_a_footer_proves_nothing(build: Any, tmp_path: Any) -> None:
    """With no footer nonce, a bare signal in the log repairs nothing."""
    run = build_run(build, {"s": one_step()}, tmp_path)
    task = b"Do the work.\n"
    (run.run_dir / "s-task-r1.md").write_bytes(task)
    (run.run_dir / "s-task-r1.log").write_text("work\nS_DONE\n")
    resumed = _snapshot("s", task_sha256=hashlib.sha256(task).hexdigest())
    (run.run_dir / "resume.json").write_text(json.dumps(resumed))
    ran: list[str] = []
    stub = stub_invoke()

    def invoke(*args: Any, **kwargs: Any) -> Any:
        """Note the step, then answer as the stub does."""
        ran.append(str(kwargs.get("sid")))
        return stub(*args, **kwargs)

    assert task_snapshot(run, "s") is None
    drive(run, run.pipe, invoke, resumed=resumed)

    assert ran == ["s"]
    assert ledger_of(run.run_dir)["steps"]["s"]["via"] != "auto-repair"
