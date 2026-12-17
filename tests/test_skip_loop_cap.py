# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A skip back into a step at its round cap routes to `on_exhausted`.

Source: `glide/routedecide.py`. A skip and an edge share one loop-cap check.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from builders import stub_invoke
from glide.router import drive
from test_authority import build_run


class TestSkipLoopCap:
    """A skip target obeys the cap, the same as an edge does."""

    def test_a_skip_into_a_capped_step_routes_to_on_exhausted(
        self, build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A skip back into a step at its round cap ends at `on_exhausted`.

        Source: routedecide.py. The skip branch returned before the cap check, so a
        step that skipped to itself ran past `max_rounds` until the step guard.
        """
        steps = {
            "s": {
                "record_as": "S",
                "bindings": {"X": "work"},
                "require_file": "f.json",
                "skip_when_empty": "s",
                "max_rounds": 1,
                "on_exhausted": "rejected",
                "when": {"S_DONE": "s"},
            }
        }
        run = build_run(build, steps, tmp_path, ends=["completed", "rejected"])
        monkeypatch.setattr("glide.router.STEP_GUARD", 5)
        original = stub_invoke({"s": "S_DONE"})
        calls: list[str] = []

        def invoke(*args: Any, **kwargs: Any) -> tuple[str, dict[str, Any]]:
            calls.append("s")
            Path(args[2]).parent.joinpath("f.json").write_text("")
            return original(*args, **kwargs)

        outcome = drive(run, run.pipe, invoke)
        assert outcome["state"] == "rejected"
        assert len(calls) == 1
