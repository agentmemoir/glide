# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A refused rerun of a finished run leaves the run's recorded outcome in place.

Source: `glide/runner_app.py` (`execute`), `glide/runprep.py` (`guard_finished`).
A refusal is not an outcome of the run, so it must not replace `result.json`.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from builders import stub_invoke
from glide.cliparse import EXIT_CONFIG
from glide.outcomerecord import RESULT_FILENAME
from glide.runner_app import execute
from test_hook_outcomes import _args, _run


def test_a_refused_rerun_keeps_the_completed_record(
    build: Any, tmp_path: Path, monkeypatch: Any
) -> None:
    """A completed run refused on rerun keeps `done` in `result.json`."""
    run = _run(build, tmp_path, monkeypatch, {}, stub_invoke())
    assert execute(run, _args()) == 0
    before = (run.run_dir / RESULT_FILENAME).read_text()
    assert json.loads(before)["state"] == "done"

    assert execute(run, _args()) == EXIT_CONFIG

    assert (run.run_dir / RESULT_FILENAME).read_text() == before
