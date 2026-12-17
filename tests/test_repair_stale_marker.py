# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A failed repair marker stops naming a step once a later completion lands.

Source: `glide/repair.py` (`retry_step`), `glide/markdone.py` (`mark_done`).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from builders import resume_of
from glide.markdone import mark_done
from glide.recovery import REPAIR_FILENAME
from glide.router import drive
from steps import edge_step, one_step
from test_authority import build_run
from test_repair import _finished, _snapshot


class _Reached(Exception):
    """Raised by the invoke stub to stop the run at the first harness call."""


def test_a_later_completion_clears_a_failed_repair_marker(
    build: Any, tmp_path: Path
) -> None:
    """After s completes by mark-done, the marker must not rewind the run to s."""
    run = build_run(build, {"s": edge_step(S_DONE="t"), "t": one_step()}, tmp_path)
    _finished(run, "s", "S_DONE")
    (run.run_dir / "resume.json").write_text(json.dumps(_snapshot("s")))
    marker = run.run_dir / REPAIR_FILENAME
    marker.write_text(
        json.dumps({"step": "s", "status": "failed", "error": "injected"})
    )

    mark_done(run, "s", "S_DONE")
    assert resume_of(run.run_dir)["current"] == "t"

    invoked: list[str] = []

    def invoke(*args: Any, **__: Any) -> tuple[str, dict[str, Any]]:
        invoked.append(Path(args[1]).name)
        raise _Reached

    with pytest.raises(_Reached):
        drive(run, run.pipe, invoke, resumed=resume_of(run.run_dir))

    assert invoked and invoked[0].startswith("t-"), invoked
    assert not marker.exists()
