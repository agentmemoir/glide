# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A task-hash mismatch on resume must not delete what the step run again needs.

Source: `glide/scratch.py` `_clean_step_scratch`. A loop step's first round is
completed and pins its `require_file`. If its next round's task file changes before
resume, the cleanup used to unlink that file and the ledger check then failed. It
also used to unlink the copy of `snapshot.from` that no round had pinned yet, and
the next copy was then taken from the edited file.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from builders import stub_invoke
from conftest import resume_of, run_args, stub_engine
from glide.cliparse import EXIT_CONFIG, EXIT_INTERRUPTED, EXIT_OK
from glide.router import drive
from glide.runner_app import execute
from steps import one_step
from test_authority import build_run

SNAPSHOT = {"from": "draft.txt", "to": "before.txt"}


def _writer(crash_at: int | None) -> Any:
    """Return a harness stub that writes `f.json` and signals, crashing on one call.

    Args:
        crash_at: The 1-based call that raises before doing any work, or `None`.

    Returns:
        A callable matching the router's `invoke` signature.
    """
    original = stub_invoke({"s": "S_DONE"})
    calls: list[int] = []

    def invoke(*args: Any, **kwargs: Any) -> tuple[str, dict[str, Any]]:
        calls.append(1)
        if crash_at == len(calls):
            raise RuntimeError("simulated crash")
        Path(args[2]).parent.joinpath("f.json").write_text('{"x": 1}')
        return original(*args, **kwargs)

    return invoke


def test_mismatch_cleanup_keeps_an_artifact_pinned_by_an_earlier_round(
    build: Any, tmp_path: Path
) -> None:
    """Resume after an edited task keeps round one's `f.json` and finishes the loop."""
    steps = {
        "s": {
            "record_as": "S",
            "bindings": {"X": "work"},
            "require_file": "f.json",
            "max_rounds": 2,
            "on_exhausted": "rejected",
            "when": {"S_DONE": "s"},
        }
    }
    run = build_run(build, steps, tmp_path, ends=["completed", "rejected"])
    with pytest.raises(RuntimeError, match="simulated crash"):
        drive(run, run.pipe, _writer(crash_at=2))
    snapshot = resume_of(run.run_dir)
    assert snapshot["current"] == "s"
    (run.run_dir / str(snapshot["task_file"])).write_text("edited after the crash")

    resumed = build_run(build, steps, tmp_path, ends=["completed", "rejected"])
    outcome = drive(resumed, resumed.pipe, _writer(crash_at=None), snapshot)
    assert outcome["state"] == "rejected"


@pytest.mark.parametrize("required", [None, "draft.txt", "./draft.txt", "before.txt"])
def test_a_step_run_again_keeps_its_input_and_the_copy_from_before_its_edit(
    build: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    required: str | None,
) -> None:
    """The task changed after an interrupted edit, so the step runs again."""
    step = one_step(snapshot=SNAPSHOT)
    if required:
        step["require_file"] = required
    run_dir = build_run(build, {"s": step}, tmp_path).run_dir
    draft = run_dir / "draft.txt"
    draft.write_text("original")
    found: list[str] = []
    signal = stub_invoke({"s": "S_DONE"})

    def invoke(*args: Any, **kwargs: Any) -> Any:
        """Edit the draft, as a reviser does, and interrupt the first call."""
        found.append(draft.read_text() if draft.is_file() else "gone")
        draft.write_text("edited")
        if len(found) == 1:
            raise KeyboardInterrupt
        return signal(*args, **kwargs)

    stub_engine(monkeypatch)
    monkeypatch.setattr("glide.invoke.invoke", invoke)
    first = execute(build_run(build, {"s": step}, tmp_path), run_args())
    assert first == EXIT_INTERRUPTED
    (run_dir / str(resume_of(run_dir)["task_file"])).write_text("edited task")

    code = execute(build_run(build, {"s": step}, tmp_path), run_args())

    assert (run_dir / "before.txt").read_text() == "original"
    assert (code, found) == (EXIT_OK, ["original", "edited"])


@pytest.mark.parametrize(
    ("plain_resumes", "required"),
    [(0, "draft.txt"), (1, "draft.txt"), (1, "./draft.txt")],
)
def test_a_step_run_again_drops_what_it_wrote_where_there_was_no_source(
    build: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    plain_resumes: int,
    required: str,
) -> None:
    """No source when the visit started, so the partial file is not an input."""
    step = one_step(snapshot=SNAPSHOT, require_file=required)
    run_dir = build_run(build, {"s": step}, tmp_path).run_dir
    draft = run_dir / "draft.txt"
    calls: list[int] = []
    signal = stub_invoke({"s": "S_DONE"})

    def invoke(*args: Any, **kwargs: Any) -> Any:
        """Write part of the file once, be interrupted, then signal, writing nothing."""
        calls.append(1)
        if len(calls) == 1:
            draft.write_text("partial")
        if len(calls) <= 1 + plain_resumes:
            raise KeyboardInterrupt
        return signal(*args, **kwargs)

    stub_engine(monkeypatch)
    monkeypatch.setattr("glide.invoke.invoke", invoke)
    for _ in range(1 + plain_resumes):
        assert execute(build_run(build, {"s": step}, tmp_path), run_args()) == (
            EXIT_INTERRUPTED
        )
    assert not (run_dir / "before.txt").exists()
    (run_dir / str(resume_of(run_dir)["task_file"])).write_text("edited task")
    capsys.readouterr()

    code = execute(build_run(build, {"s": step}, tmp_path), run_args())

    assert not (run_dir / "before.txt").exists()
    assert not draft.exists()
    assert code == EXIT_CONFIG
    assert "draft.txt missing" in capsys.readouterr().out


def test_a_visit_after_the_resumed_one_takes_the_first_copy(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The step routes to itself, and that is a new visit."""
    step = {
        "record_as": "S",
        "bindings": {"X": "work"},
        "snapshot": SNAPSHOT,
        "require_file": "draft.txt",
        "max_rounds": 3,
        "on_exhausted": "rejected",
        "when": {"S_DONE": "s"},
    }
    ends = ["completed", "rejected"]
    run_dir = build_run(build, {"s": step}, tmp_path, ends=ends).run_dir
    copy = run_dir / "before.txt"
    copied: list[bool] = []
    signal = stub_invoke({"s": "S_DONE"})

    def invoke(*args: Any, **kwargs: Any) -> Any:
        """Interrupt the first call, then write the source and signal."""
        copied.append(copy.is_file())
        (run_dir / "draft.txt").write_text(f"call {len(copied)}")
        if len(copied) == 1:
            raise KeyboardInterrupt
        return signal(*args, **kwargs)

    stub_engine(monkeypatch)
    monkeypatch.setattr("glide.invoke.invoke", invoke)
    for _ in range(2):
        execute(build_run(build, {"s": step}, tmp_path, ends=ends), run_args())

    assert copied == [False, False, True]
    assert copy.read_text() == "call 2"


def test_a_resume_with_no_unfinished_visit_takes_the_first_copy(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A blocked signal ends the visit, and the owner then adds the source."""
    step = one_step(snapshot=SNAPSHOT, require_file="draft.txt")
    run_dir = build_run(build, {"s": step}, tmp_path).run_dir
    draft = run_dir / "draft.txt"
    blocked = stub_invoke({"s": "S_BLOCKED"})
    done = stub_invoke({"s": "S_DONE"})

    def invoke(*args: Any, **kwargs: Any) -> Any:
        """Signal blocked while the source is missing, then edit it."""
        if not draft.is_file():
            return blocked(*args, **kwargs)
        draft.write_text("edited")
        return done(*args, **kwargs)

    stub_engine(monkeypatch)
    monkeypatch.setattr("glide.invoke.invoke", invoke)
    execute(build_run(build, {"s": step}, tmp_path), run_args())
    assert "task_sha256" not in resume_of(run_dir)
    draft.write_text("original")

    code = execute(build_run(build, {"s": step}, tmp_path), run_args())

    assert (code, (run_dir / "before.txt").read_text()) == (EXIT_OK, "original")


def test_a_source_absent_on_the_first_visit_is_copied_on_a_later_one(
    build: Any, tmp_path: Path
) -> None:
    """No source, no copy: the first visit that finds `snapshot.from` takes it."""
    steps = {
        "s": {
            "record_as": "S",
            "bindings": {"X": "work"},
            "snapshot": SNAPSHOT,
            "max_rounds": 2,
            "on_exhausted": "rejected",
            "when": {"S_DONE": "s"},
        }
    }
    run = build_run(build, steps, tmp_path, ends=["completed", "rejected"])
    copy = run.run_dir / "before.txt"
    copied: list[bool] = []
    signal = stub_invoke({"s": "S_DONE"})

    def invoke(*args: Any, **kwargs: Any) -> Any:
        """Write the source, which does not exist before the first call."""
        copied.append(copy.is_file())
        (run.run_dir / "draft.txt").write_text(f"round {len(copied)}")
        return signal(*args, **kwargs)

    outcome = drive(run, run.pipe, invoke)

    assert (outcome["state"], copied) == ("rejected", [False, True])
    assert copy.read_text() == "round 1"
