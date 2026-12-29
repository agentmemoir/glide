# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A crash around the final commit neither reruns the step nor leaves a stale record.

Sources: ``glide/routelog.py`` (the terminal resume state carries the proof of its
step), ``glide/runner_app.py`` and ``glide/recoverapp.py`` (``result.json`` is
written before the ``run.json`` marker). Regression tests for glide issue #215.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from builders import stub_invoke
from glide import recoverapp, runner_app
from glide.runner_app import execute, recover
from steps import edge_step, one_step
from test_authority import build_run
from test_markdone_record import _blocked_run, _lookup

ENDS = ["completed", "rejected", "blocked"]
ARGS = SimpleNamespace(fresh=False, customize_harness=False, resume=False)
RECORDS = ("write_result", "write_outcome")


class Crash(RuntimeError):
    """The process ended at the simulated boundary."""


def crash(*_args: Any, **_kwargs: Any) -> Any:
    """Stop the process here."""
    raise Crash


def stop_at_records(patch: pytest.MonkeyPatch, module: Any, after_first: bool) -> None:
    """Stop the process before the first terminal record, or right after it."""
    for name in RECORDS:
        real = getattr(module, name)

        def stop(*args: Any, real: Any = real) -> None:
            """Write the record when asked to, then stop."""
            if after_first:
                real(*args)
            raise Crash

        patch.setattr(module, name, stop)


def start(
    build: Any, root: Path, steps: dict[str, Any], patch: pytest.MonkeyPatch
) -> tuple[Any, list[str]]:
    """Start the run in a new process.

    Returns:
        The run, and the steps a harness was launched for.
    """
    run = build_run(build, steps, root, ends=ENDS)
    plan = run.plan
    launched: list[str] = []
    stub = stub_invoke()

    def unchanged_plan(*_: Any, **__: Any) -> tuple[Any, bool]:
        """Keep the decided plan."""
        return plan, False

    def invoke(*args: Any, **kwargs: Any) -> Any:
        """Record the launch, then signal."""
        launched.append(str(kwargs["sid"]))
        return stub(*args, **kwargs)

    patch.setattr("glide.runner_app._lookup", lambda: _lookup)
    patch.setattr("glide.runner_app.plan_harnesses", unchanged_plan)
    patch.setattr("glide.invoke.invoke", invoke)
    execute(run, ARGS)
    return run, launched


def states(run: Any) -> tuple[str, str]:
    """Return the states ``run.json`` and ``result.json`` record."""
    marker = json.loads((run.run_dir / "run.json").read_text())
    record = json.loads((run.run_dir / "result.json").read_text())
    return marker["state"], record["state"]


@pytest.mark.parametrize("after_first", [False, True])
@pytest.mark.parametrize(
    ("step", "expected"),
    [
        (one_step(), ("completed", "done")),
        (edge_step(S_DONE="completed"), ("completed", "done")),
        (
            {**edge_step(S_DONE="s"), "max_rounds": 1, "on_exhausted": "rejected"},
            ("rejected", "failed"),
        ),
    ],
    ids=["end", "edge", "exhausted"],
)
def test_a_finished_step_is_not_launched_again(
    build: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    step: dict[str, Any],
    expected: tuple[str, str],
    after_first: bool,
) -> None:
    """The final commit landed, so the next start only writes the records."""
    with monkeypatch.context() as patch:
        stop_at_records(patch, runner_app, after_first)
        with pytest.raises(Crash):
            start(build, tmp_path, {"s": step}, patch)

    run, launched = start(build, tmp_path, {"s": step}, monkeypatch)

    assert (launched, states(run)) == ([], expected)


def test_a_repair_cut_before_its_rewind_does_not_launch_the_step(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The repair recorded the end step, so the next start finishes the run."""
    steps = {"s": one_step()}
    for boundary in ("glide.router.commit", "glide.repair._rewind_resume"):
        with monkeypatch.context() as patch:
            patch.setattr(boundary, crash)
            with pytest.raises(Crash):
                start(build, tmp_path, steps, patch)

    run, launched = start(build, tmp_path, steps, monkeypatch)

    assert (launched, states(run)) == ([], ("completed", "done"))
    assert not (run.run_dir / "repair.json").exists()


@pytest.mark.parametrize("after_first", [False, True])
@pytest.mark.parametrize("mark_done", [False, True])
def test_a_continued_blocked_run_ends_with_records_that_agree(
    build: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mark_done: bool,
    after_first: bool,
) -> None:
    """A stop at the records of the finish leaves neither file saying blocked."""
    steps = {"s": one_step()}
    run = _blocked_run(build, tmp_path, monkeypatch, steps, ends=ENDS)
    assert states(run) == ("blocked", "blocked")
    with monkeypatch.context() as patch:
        stop_at_records(patch, recoverapp if mark_done else runner_app, after_first)
        with pytest.raises(Crash):
            if mark_done:
                recover(run, SimpleNamespace(mark_done=("s", "S_DONE"), force=False))
            else:
                start(build, tmp_path, steps, patch)

    run, launched = start(build, tmp_path, steps, monkeypatch)

    assert (launched, states(run)) == ([], ("completed", "done"))


@pytest.mark.parametrize(
    "step",
    [
        one_step(end="blocked"),
        edge_step(S_DONE="blocked"),
        {**edge_step(S_DONE="completed"), "skip_when_empty": "blocked"},
        {**edge_step(S_DONE="s"), "max_rounds": 1, "on_exhausted": "blocked"},
    ],
    ids=["end", "edge", "skip", "exhausted"],
)
def test_a_step_that_ends_the_run_as_blocked_still_runs_on_resume(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, step: dict[str, Any]
) -> None:
    """A blocked end is resumable, however the run reaches it (glide issue #224)."""
    starts = [start(build, tmp_path, {"s": step}, monkeypatch) for _ in range(3)]

    assert [launched for _, launched in starts] == [["s"]] * 3
    assert states(starts[-1][0]) == ("blocked", "blocked")


def test_mark_done_records_a_step_whose_edge_ended_the_run_blocked(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``--mark-done`` takes another signal, as after a step's blocked end."""
    steps = {"s": edge_step(S_DONE="blocked", S_APPROVED="completed")}
    run, _ = start(build, tmp_path, steps, monkeypatch)

    code = recover(run, SimpleNamespace(mark_done=("s", "S_APPROVED"), force=False))

    assert (code, states(run)) == (0, ("completed", "done"))
