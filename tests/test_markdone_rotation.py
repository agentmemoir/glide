# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A --mark-done recovery does not consume a rotation slot.

Source: `glide/markdone.py` (`mark_done`), `glide/run.py` (`merge_rotation`).
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from glide.cliparse import EXIT_OK
from glide.rotation import load_rotation
from glide.runner_app import recover
from steps import one_step
from test_markdone_record import _blocked_run


def test_mark_done_keeps_the_durable_rotation_count(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A recovered blocked step leaves the rotation file unchanged."""
    run = _blocked_run(build, tmp_path, monkeypatch, {"s": one_step()})
    resume_path = run.run_dir / "resume.json"
    resume = json.loads(resume_path.read_text())
    # The blocked invocation recorded its option index, which is not a slot count.
    resume["harness_use"]["s"] = 1
    resume_path.write_text(json.dumps(resume))

    recovered = recover(run, SimpleNamespace(mark_done=("s", "S_DONE"), force=False))

    assert recovered == EXIT_OK
    assert load_rotation(run.state_dir, run.rotation_key).get("s", 0) == 0
