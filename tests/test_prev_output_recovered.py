# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""``prev_output`` holds the predecessor's output after a recovered completion.

Sources: ``glide/markdone.py`` (a recovery event records its route) and
``glide/dominate.py`` (the predecessor lookup). Regression tests for glide issue #212.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from builders import HARNESS_A, resume_of, stub_invoke
from glide.authority import strip_nonce_footer
from glide.markdone import mark_done
from glide.router import drive
from glide.runprep import load_resume
from test_authority import build_run
from test_resume_capped_repair import Crash, crash

PREV = {"X": {"prev_output": True}}
CHAIN = {
    "b": {"record_as": "B", "bindings": {"X": "work"}, "when": {"B_DONE": "c"}},
    "c": {"record_as": "C", "bindings": PREV, "end": "completed"},
}
# `r` routes to `f` in its first round and to `z` in its second.
LOOP = {
    "d": {"record_as": "D", "bindings": {"X": "work"}, "when": {"D_DONE": "r"}},
    "r": {
        "record_as": "R",
        "bindings": PREV,
        "max_rounds": 3,
        "on_exhausted": "completed",
        "when": {"R_DONE": "z", "R_REVISE": "f"},
    },
    "f": {
        "record_as": "F",
        "bindings": PREV,
        "max_rounds": 3,
        "on_exhausted": "completed",
        "when": {"F_DONE": "r"},
    },
    "z": {"record_as": "Z", "bindings": PREV, "end": "completed"},
}
BLOCK_C = {"c": "C_BLOCKED"}


def _prompt(run: Any, step: str, visit: int) -> str:
    """Return a prompt as rendered, without its nonce footer."""
    return strip_nonce_footer((run.run_dir / f"{step}-task-r{visit}.md").read_text())


def _complete(build: Any, root: Path, patch: pytest.MonkeyPatch, how: str) -> Any:
    """Complete `b` in the named way, then let `c` end blocked.

    Returns:
        The run.
    """
    run = build_run(build, CHAIN, root)
    if how == "normal":
        drive(run, run.pipe, stub_invoke(BLOCK_C))
        return run
    if how == "repair":
        with patch.context() as crashed:
            crashed.setattr("glide.router.commit", crash)
            with pytest.raises(Crash):
                drive(run, run.pipe, stub_invoke())
        run = build_run(build, CHAIN, root)
        repaired = drive(run, run.pipe, stub_invoke(), resume_of(run.run_dir))
        assert repaired["state"] == "repair_pending"
    else:
        drive(run, run.pipe, stub_invoke({"b": "B_BLOCKED"}))
        run = build_run(build, CHAIN, root)
        mark_done(run, "b", "B_DONE")
    run = build_run(build, CHAIN, root)
    blocked = drive(run, run.pipe, stub_invoke(BLOCK_C), resume_of(run.run_dir))
    assert blocked["state"] == "blocked"
    return run


def _drop_routes(run_dir: Path, step: str) -> None:
    """Make the events of ``step`` look as a recovery wrote them before #212."""
    saved = resume_of(run_dir)
    for event in saved["events"]:
        if event["step"] == step:
            event.pop("routed_to", None)
    (run_dir / "resume.json").write_text(json.dumps(saved))


def _from_step(build: Any, root: Path, steps: dict[str, Any], step: str) -> Any:
    """Run again with ``--from-step``.

    Returns:
        The run.
    """
    run = build_run(build, steps, root)
    args = SimpleNamespace(resume=False, from_step=step, fresh=False)
    drive(run, run.pipe, stub_invoke(), load_resume(run, args))
    return run


@pytest.mark.parametrize("older_file", [False, True], ids=["new-file", "older-file"])
@pytest.mark.parametrize("how", ["normal", "repair", "mark-done"])
def test_from_step_renders_the_output_of_a_recovered_predecessor(
    build: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    how: str,
    older_file: bool,
) -> None:
    """Both prompts of `c` hold the output of `b`, however `b` completed."""
    run = _complete(build, tmp_path, monkeypatch, how)
    output = resume_of(run.run_dir)["outputs"]["b"]
    assert f"ran {HARNESS_A} for b" in output
    if older_file:
        _drop_routes(run.run_dir, "b")

    _from_step(build, tmp_path, CHAIN, "c")

    assert output in _prompt(run, "c", 1)
    assert _prompt(run, "c", 2) == _prompt(run, "c", 1)


@pytest.mark.parametrize("step", ["f", "z"])
def test_an_older_file_keeps_the_route_of_each_visit(
    build: Any, tmp_path: Path, step: str
) -> None:
    """`r` is the predecessor of `f` by its first visit and of `z` by its second."""
    run = build_run(build, LOOP, tmp_path)
    base = {"z": "Z_BLOCKED"}
    first = stub_invoke({**base, "r": "R_REVISE"})
    later = stub_invoke(base)

    def invoke(*args: Any, **kwargs: Any) -> Any:
        """Ask for a revision in the first round only."""
        early = args[1].name == "r-task-r1.md"
        return (first if early else later)(*args, **kwargs)

    assert drive(run, run.pipe, invoke)["state"] == "blocked"
    _drop_routes(run.run_dir, "r")
    run = build_run(build, LOOP, tmp_path)

    args = SimpleNamespace(resume=False, from_step=step, fresh=False)
    resumed = load_resume(run, args)

    assert resumed is not None and resumed["prev_step"] == "r"
