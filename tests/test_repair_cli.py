# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The caller contract for a repair tick.

``repair_pending`` is a normal no-launch outcome: ``result.json`` carries the
state and the repair reason, the resume state is kept, and no terminal
``run.json`` marker is written, so the next tick re-proves the repair and
advances.

Source: ``glide/runner_app.py``, ``glide/outcomerecord.py``, ``glide/recovery.py``.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from glide.outcomerecord import RESULT_FILENAME
from glide.plan import save_plan
from glide.recovery import REPAIR_PENDING
from glide.runner_app import execute
from steps import one_step
from test_authority import build_run
from test_repair import _finished, _forbid_harness, _snapshot


def _lookup(name: str) -> str:
    """Resolve every harness to a stub path."""
    return f"/stub/{name}"


def _args() -> SimpleNamespace:
    """Return the CLI arguments a resume tick reads."""
    return SimpleNamespace(fresh=False, customize_harness=False, resume=True)


class TestRepairTickAtTheCli:
    """A repair tick is a durable no-launch tick, not a finished run."""

    def test_repair_pending_writes_result_json_and_keeps_resume(
        self, build: Any, tmp_path: Path, monkeypatch: Any
    ) -> None:
        """The tick writes the reason to result.json, launches nothing, no run.json."""
        run = build_run(build, {"s": one_step()}, tmp_path)
        plan = run.plan
        assert plan is not None
        _finished(run, "s", "S_DONE")
        snapshot = _snapshot("s")
        (run.run_dir / "resume.json").write_text(json.dumps(snapshot))
        save_plan(run.run_dir, plan)

        def unchanged_plan(*_: Any, **__: Any) -> tuple[dict[str, Any], bool]:
            return plan, False

        monkeypatch.setattr("glide.runner_app._lookup", lambda: _lookup)
        monkeypatch.setattr("glide.runner_app.plan_harnesses", unchanged_plan)
        monkeypatch.setattr("glide.invoke.invoke", _forbid_harness)

        assert execute(run, _args()) == 0
        record = json.loads((run.run_dir / RESULT_FILENAME).read_text())
        assert record["state"] == REPAIR_PENDING
        assert record["step"] == "s"
        assert record["via"] == "auto-repair"
        assert isinstance(record["reason"], str) and record["reason"]
        assert not (run.run_dir / "run.json").exists()
        assert (run.run_dir / "resume.json").is_file()

    def test_the_next_tick_resumes_and_writes_done(
        self, build: Any, tmp_path: Path, monkeypatch: Any
    ) -> None:
        """The paused run resumes from its state files and records done."""
        run = build_run(build, {"s": one_step()}, tmp_path)
        plan = run.plan
        assert plan is not None
        _finished(run, "s", "S_DONE")
        snapshot = _snapshot("s")
        (run.run_dir / "resume.json").write_text(json.dumps(snapshot))
        save_plan(run.run_dir, plan)

        def unchanged_plan(*_: Any, **__: Any) -> tuple[dict[str, Any], bool]:
            return plan, False

        monkeypatch.setattr("glide.runner_app._lookup", lambda: _lookup)
        monkeypatch.setattr("glide.runner_app.plan_harnesses", unchanged_plan)
        monkeypatch.setattr("glide.invoke.invoke", _forbid_harness)
        assert execute(run, _args()) == 0
        assert json.loads((run.run_dir / RESULT_FILENAME).read_text())["state"] == (
            REPAIR_PENDING
        )

        assert execute(run, _args()) == 0
        record = json.loads((run.run_dir / RESULT_FILENAME).read_text())
        assert record["state"] == "done"
        assert record["step"] == "s"
        assert json.loads((run.run_dir / "run.json").read_text())["state"] == (
            "completed"
        )
