# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The stable ``result.json`` contract written for every run outcome.

Source: ``glide/outcomerecord.py``, ``glide/runner_app.py``.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from builders import stub_invoke
from glide.outcomerecord import RESULT_FILENAME
from glide.runner_app import execute
from steps import edge_step, one_step
from test_authority import build_run


def _lookup(name: str) -> str:
    """Resolve every harness to a stub path."""
    return f"/stub/{name}"


def _run(
    build: Any,
    tmp_path: Path,
    monkeypatch: Any,
    invoke: Any,
    *,
    expect: int = 0,
    **kwargs: Any,
) -> Any:
    """Build a run and execute it live with a stubbed harness.

    Args:
        build: The pipeline-builder fixture.
        tmp_path: The temp directory.
        monkeypatch: The pytest monkeypatch fixture.
        invoke: The stub harness.
        expect: The expected process exit code.
        **kwargs: Forwarded to the pipeline builder, for ``ends`` and the like.

    Returns:
        The run, after one live execution.
    """
    steps = kwargs.pop("steps", {"s": one_step()})
    run = build_run(build, steps, tmp_path, **kwargs)
    plan = run.plan
    assert plan is not None

    def unchanged_plan(*_: Any, **__: Any) -> tuple[dict[str, Any], bool]:
        return plan, False

    monkeypatch.setattr("glide.runner_app._lookup", lambda: _lookup)
    monkeypatch.setattr("glide.runner_app.plan_harnesses", unchanged_plan)
    monkeypatch.setattr("glide.invoke.invoke", invoke)
    args = SimpleNamespace(fresh=False, customize_harness=False, resume=False)
    assert execute(run, args) == expect
    return run


def _record(run: Any) -> dict[str, Any]:
    """Return the written ``result.json``."""
    return json.loads((run.run_dir / RESULT_FILENAME).read_text())


def test_a_completed_run_writes_done(
    build: Any, tmp_path: Path, monkeypatch: Any
) -> None:
    """A success maps to ``done`` with the completing step and end state."""
    run = _run(build, tmp_path, monkeypatch, stub_invoke())

    record = _record(run)
    assert record["state"] == "done"
    assert record["step"] == "s"
    assert record["next"] == "completed"
    assert record["reason"].startswith("S_DONE")


def test_a_rejected_run_writes_failed(
    build: Any, tmp_path: Path, monkeypatch: Any
) -> None:
    """A non-success end maps to ``failed`` with the end state and signal."""
    steps = {"s": edge_step(S_REJECTED="rejected")}
    run = _run(
        build,
        tmp_path,
        monkeypatch,
        stub_invoke({"s": "S_REJECTED"}),
        steps=steps,
        ends=("completed", "rejected"),
        expect=1,
    )

    record = _record(run)
    assert record["state"] == "failed"
    assert record["step"] == "s"
    assert record["next"] == "rejected"
    assert record["reason"].startswith("S_REJECTED")


def test_a_blocked_run_writes_blocked(
    build: Any, tmp_path: Path, monkeypatch: Any
) -> None:
    """A blocked signal maps to ``blocked`` and stays on its step."""
    run = _run(build, tmp_path, monkeypatch, stub_invoke({"s": "S_BLOCKED"}), expect=1)

    record = _record(run)
    assert record["state"] == "blocked"
    assert record["step"] == "s"
    assert record["next"] == "s"
    assert record["reason"].startswith("S_BLOCKED")
