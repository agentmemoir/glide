# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A start refused by configuration keeps the blocked outcome on disk.

Source: `glide/runner_app.py` (`live`, `execute`), `glide/runprep.py` (`guard_finished`).
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from glide.cliparse import EXIT_CONFIG
from glide.outcomerecord import RESULT_FILENAME
from glide.runner_app import execute
from steps import one_step
from test_markdone_record import _blocked_run


def test_refused_resume_keeps_the_blocked_record(
    build: Any, tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A resume naming an unknown step is refused and leaves result.json as it was."""
    run = _blocked_run(build, tmp_path, monkeypatch, {"s": one_step()})
    before = (run.run_dir / RESULT_FILENAME).read_text()
    args = SimpleNamespace(
        fresh=False, customize_harness=False, resume=True, from_step="ghost"
    )

    assert execute(run, args) == EXIT_CONFIG
    assert (run.run_dir / RESULT_FILENAME).read_text() == before
