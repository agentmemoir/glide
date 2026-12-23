# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The crash journal is checked for shape before it is replayed.

Source: ``glide/commit.py``, ``glide/recovery.py``. A journal of the right
version and keys, but with a wrong type or an unknown target, used to crash with
a raw ``TypeError`` or ``KeyError``, or to report a run completed.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from builders import HARNESS_A, stub_invoke
from glide.commit import COMMIT_VERSION, read_pending
from glide.errors import Fail
from glide.router import drive
from steps import one_step
from test_authority import build_run


def _pending(**overrides: Any) -> dict[str, Any]:
    """Return a well-formed advance record, with overrides applied."""
    record: dict[str, Any] = {
        "version": COMMIT_VERSION,
        "kind": "advance",
        "step": "s",
        "signal": "S_DONE",
        "harness": HARNESS_A,
        "task_file": "s-task-r1.md",
        "resume_after": {"current": "completed"},
    }
    record.update(overrides)
    return record


@pytest.mark.parametrize(
    "overrides, match",
    [
        ({"step": ["s"]}, "step"),
        ({"signal": 3}, "signal"),
        ({"harness": None}, "harness"),
        ({"resume_after": "completed"}, "resume snapshot"),
        ({"resume_after": {"transcript": 5}}, "transcript is not a list"),
        ({"resume_after": {"events": ["x"]}}, "events has an entry"),
        ({"resume_after": {"outputs": {"s": 1}}}, "outputs are not strings"),
        ({"resume_after": {"visits": {"s": "1"}}}, "visits counts"),
        ({"resume_after": {"prev_step": 7}}, "prev_step is not a string"),
        ({"kind": "bogus"}, "kind"),
        ({"kind": "terminal"}, "terminal_state"),
    ],
)
def test_a_malformed_journal_is_refused(
    tmp_path: Path, overrides: dict[str, Any], match: str
) -> None:
    """A wrong-typed or unknown-kind record fails closed when it is read."""
    (tmp_path / ".pending-commit.json").write_text(json.dumps(_pending(**overrides)))
    with pytest.raises(Fail, match=match):
        read_pending(tmp_path)


@pytest.mark.parametrize(
    "overrides",
    [
        {"resume_after": {"current": "ghost"}},
        {"step": "ghost"},
        {"kind": "terminal", "terminal_state": "ghost"},
    ],
)
def test_a_journal_naming_no_known_target_stops_the_run(
    build: Any, tmp_path: Path, overrides: dict[str, Any]
) -> None:
    """A replayed journal that names no step or end state halts, it does not crash."""
    run = build_run(build, {"s": one_step()}, tmp_path)
    (run.run_dir / ".pending-commit.json").write_text(json.dumps(_pending(**overrides)))
    with pytest.raises(Fail):
        drive(run, run.pipe, stub_invoke({"s": "S_DONE"}))
