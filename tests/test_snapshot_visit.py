# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A task-change reset keeps what a snapshot step had before its visit started.

Sources: ``glide/scratch.py`` (``open_snapshot_visit``, ``_clean_step_scratch``) and
``glide/commit.py`` (``check_resume_fields``). Regression tests for glide issue #324.
"""

from __future__ import annotations

import json
from contextlib import suppress
from pathlib import Path
from typing import Any

import pytest

from builders import resume_of, stub_invoke
from conftest import run_args
from glide.errors import Fail
from glide.markdone import mark_done
from glide.router import drive
from glide.runprep import load_resume
from test_authority import build_run

STEPS = {
    "revise": {
        "record_as": "R",
        "bindings": {"X": "work"},
        "snapshot": {"from": "draft.txt", "to": "before.txt"},
        "require_file": "draft.txt",
        "max_rounds": 3,
        "on_exhausted": "rejected",
        "when": {"REVISE_AGAIN": "revise", "REVISE_DONE": "check"},
    },
    "check": {
        "record_as": "C",
        "bindings": {"X": "work"},
        "when": {"CHECK_DONE": "completed"},
    },
}
ENDS = ["completed", "rejected"]


class Interrupted(Exception):
    """The harness stops before it signals."""


def _tick(
    build: Any,
    root: Path,
    *,
    write: str | None = None,
    stop: str | None = "revise",
    signals: list[str] | None = None,
    **flags: Any,
) -> None:
    """Drive one tick as the CLI does: load the resume state, then run.

    Args:
        build: The pipeline-builder fixture.
        root: The working directory for the run.
        write: What each ``revise`` call writes to ``draft.txt``, if anything.
        stop: The step whose call is interrupted.
        signals: The signal of each ``revise`` call in turn, when not DONE. A call
            past the list is interrupted.
        **flags: The CLI flags of this tick.
    """
    run = build_run(build, STEPS, root, ends=ENDS)
    left = list(signals or [])

    def invoke(*args: Any, **kwargs: Any) -> Any:
        """Write the source, then signal or stop."""
        sid = str(kwargs["sid"])
        answers = None
        if sid == "revise":
            if write is not None:
                (run.run_dir / "draft.txt").write_text(write)
            if signals is not None:
                if not left:
                    raise Interrupted
                answers = {sid: left.pop(0)}
        if sid == stop and signals is None:
            Path(args[2]).write_text("worked, but never signalled\n")
            raise Interrupted
        return stub_invoke(answers)(*args, **kwargs)

    resumed = load_resume(run, run_args(**flags))
    with suppress(Interrupted):
        drive(run, run.pipe, invoke, resumed)


def _change_task(root: Path) -> None:
    """Edit the task file the resume state names, so the next tick resets."""
    run_dir = root / "rd"
    (run_dir / resume_of(run_dir)["task_file"]).write_text("edited")


def _drop_record(root: Path) -> None:
    """Make the resume state the one that 0.1.x wrote."""
    path = root / "rd" / "resume.json"
    state = resume_of(root / "rd")
    state.pop("snapshot_visit", None)
    path.write_text(json.dumps(state))


def _files(root: Path) -> tuple[str | None, str | None]:
    """Return the source and its copy, ``None`` for a file that is absent."""
    paths = (root / "rd" / name for name in ("draft.txt", "before.txt"))
    source, copy = (path.read_text() if path.exists() else None for path in paths)
    return source, copy


def _source(root: Path, text: str) -> None:
    """Put an input in the run directory before or between ticks."""
    (root / "rd").mkdir(exist_ok=True)
    (root / "rd" / "draft.txt").write_text(text)


def _record(root: Path) -> Any:
    """Return the snapshot visit the resume state holds."""
    return resume_of(root / "rd").get("snapshot_visit")


def test_a_reset_keeps_the_input_and_its_copy(build: Any, tmp_path: Path) -> None:
    """The source existed at the visit start, so both files stay."""
    _source(tmp_path, "original")
    _tick(build, tmp_path, write="edited")
    _change_task(tmp_path)
    _tick(build, tmp_path)
    assert _files(tmp_path) == ("edited", "original")


def test_a_reset_removes_what_the_visit_itself_wrote(
    build: Any, tmp_path: Path
) -> None:
    """No source at the first start: a later plain resume does not change that."""
    _tick(build, tmp_path, write="part")
    _tick(build, tmp_path)
    assert _files(tmp_path) == ("part", "part")
    _change_task(tmp_path)
    with pytest.raises(Fail, match=r"draft\.txt"):
        _tick(build, tmp_path, stop=None)
    assert _files(tmp_path) == (None, None)


def test_an_input_added_before_a_resume_is_copied(build: Any, tmp_path: Path) -> None:
    """The record does not change the copy rule."""
    _tick(build, tmp_path)
    _source(tmp_path, "by hand")
    _tick(build, tmp_path, write="edited")
    assert _files(tmp_path) == ("edited", "by hand")


def test_from_step_on_a_finished_step_records_anew(build: Any, tmp_path: Path) -> None:
    """The first copy stays, and the new visit finds both files."""
    _source(tmp_path, "original")
    _tick(build, tmp_path, write="edited", stop="check")
    assert _record(tmp_path) is None
    _tick(build, tmp_path, write="again", from_step="revise")
    assert _record(tmp_path) == {"step": "revise", "from": True, "to": True}
    _change_task(tmp_path)
    _tick(build, tmp_path)
    assert _files(tmp_path) == ("again", "original")


def test_a_later_visit_by_self_route_records_anew(build: Any, tmp_path: Path) -> None:
    """Round one starts without a source; round two has one and keeps its copy."""
    _tick(build, tmp_path, write="round", signals=["REVISE_AGAIN"])
    assert _record(tmp_path) == {"step": "revise", "from": True, "to": False}
    (tmp_path / "rd" / "draft.txt").write_text("edited")
    _change_task(tmp_path)
    _tick(build, tmp_path)
    assert _files(tmp_path) == ("edited", "round")


def test_a_blocked_signal_keeps_the_record(build: Any, tmp_path: Path) -> None:
    """The visit is still open, so the next start does not record again."""
    absent = {"step": "revise", "from": False, "to": False}
    _tick(build, tmp_path, write="part", signals=["REVISE_BLOCKED"])
    assert _record(tmp_path) == absent
    _tick(build, tmp_path)
    assert _record(tmp_path) == absent


@pytest.mark.parametrize(
    "line, kept", [("REVISE_BLOCKED", True), ("REVISE_DONE", False)]
)
def test_mark_done_drops_the_record_of_a_recorded_visit(
    build: Any, tmp_path: Path, line: str, kept: bool
) -> None:
    """Only a blocked signal leaves the visit open."""
    _tick(build, tmp_path, write="part")
    record = _record(tmp_path)
    mark_done(build_run(build, STEPS, tmp_path, ends=ENDS), "revise", line)
    assert _record(tmp_path) == (record if kept else None)


@pytest.mark.parametrize(
    "start, after",
    [("original", ("edited", "original")), (None, (None, None))],
    ids=["copy", "no-copy"],
)
def test_a_resume_state_with_no_record(
    build: Any, tmp_path: Path, start: str | None, after: tuple[str | None, str | None]
) -> None:
    """0.1.x state: keep the copy, and the source only when there is a copy."""
    if start is not None:
        _source(tmp_path, start)
    _tick(build, tmp_path, write="edited")
    _drop_record(tmp_path)
    _change_task(tmp_path)
    if start is None:
        with pytest.raises(Fail, match=r"draft\.txt"):
            _tick(build, tmp_path, stop=None)
    else:
        _tick(build, tmp_path)
    assert _files(tmp_path) == after


@pytest.mark.parametrize(
    "record",
    [
        "revise",
        {"step": 1, "from": True, "to": True},
        {"step": "revise", "from": "yes", "to": True},
        {"step": "revise", "from": True},
    ],
)
def test_a_malformed_record_is_refused(build: Any, tmp_path: Path, record: Any) -> None:
    """The field is checked on read like the other resume fields."""
    _tick(build, tmp_path)
    path = tmp_path / "rd" / "resume.json"
    path.write_text(
        json.dumps({**resume_of(tmp_path / "rd"), "snapshot_visit": record})
    )
    with pytest.raises(Fail, match="snapshot_visit"):
        _tick(build, tmp_path)
