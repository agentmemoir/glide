# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A repair that keeps failing stops the resume, and heals once its cause is gone.

Source: ``glide/repair.py`` (``MAX_ATTEMPTS``). Regression tests for glide issues
#216 and #260.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from builders import ledger_of, resume_of
from glide import repair
from glide.cliparse import EXIT_CONFIG, EXIT_OK
from glide.errors import Fail
from glide.plan import save_plan
from glide.rotation import rotation_file
from glide.router import drive
from glide.runner_app import execute
from steps import one_step
from test_authority import build_run
from test_repair import _finished, _forbid_harness, _snapshot
from test_repair_cli import _args, _lookup


def _crashed_after_signal(
    build: Any, root: Path, step: dict[str, Any] | None = None, **pipeline: Any
) -> Any:
    """Return a run that crashed after its signal, with one more log line."""
    run = build_run(build, {"s": step or one_step()}, root, **pipeline)
    _finished(run, "s", "S_DONE")
    with (run.run_dir / "s-task-r1.log").open("a") as log:
        log.write("one more line\n")
    (run.run_dir / "resume.json").write_text(json.dumps(_snapshot("s")))
    return run


def _stub_cli(run: Any, monkeypatch: Any) -> None:
    """Let ``execute`` resume the run with stub harnesses that must not launch."""
    plan = run.plan
    save_plan(run.run_dir, plan)

    def unchanged_plan(*_: Any, **__: Any) -> tuple[Any, bool]:
        return plan, False

    monkeypatch.setattr("glide.runner_app._lookup", lambda: _lookup)
    monkeypatch.setattr("glide.runner_app.plan_harnesses", unchanged_plan)
    monkeypatch.setattr("glide.invoke.invoke", _forbid_harness)


def test_a_lasting_repair_error_stops_the_resume_until_it_is_fixed(
    build: Any, tmp_path: Path, monkeypatch: Any, capsys: Any
) -> None:
    """Two resumes retry, every later one exits 2, and write access heals the run."""
    run = _crashed_after_signal(build, tmp_path)
    _stub_cli(run, monkeypatch)
    log = run.run_dir / "s-task-r1.log"

    log.chmod(0o400)
    codes = [execute(run, _args()) for _ in range(4)]

    assert codes == [0, 0, 2, 2]
    failed = json.loads((run.run_dir / "result.json").read_text())
    assert failed["state"] == "failed"
    for part in ("step 's'", "attempt 4", "cannot append to", "then resume"):
        assert part in failed["reason"]
    assert failed["reason"] in capsys.readouterr().out
    assert resume_of(run.run_dir)["current"] == "s"

    log.chmod(0o600)
    assert [execute(run, _args()) for _ in range(2)] == [0, 0]
    assert json.loads((run.run_dir / "run.json").read_text())["state"] == "completed"
    assert ledger_of(run.run_dir)["steps"]["s"]["via"] == "auto-repair"


def test_a_task_file_that_is_not_utf8_stops_every_resume_at_once(
    build: Any, tmp_path: Path, monkeypatch: Any, capsys: Any
) -> None:
    """No retry can record the step, so the first resume exits 2 and names the file."""
    run = _crashed_after_signal(build, tmp_path)
    _stub_cli(run, monkeypatch)
    task = run.run_dir / "s-task-r1.md"
    task.write_bytes(b"\xff" + task.read_bytes())
    snapshot = _snapshot("s", task_sha256=hashlib.sha256(task.read_bytes()).hexdigest())
    (run.run_dir / "resume.json").write_text(json.dumps(snapshot))

    for _ in range(2):
        assert execute(run, _args()) == 2
        failed = json.loads((run.run_dir / "result.json").read_text())
        assert failed["state"] == "failed"
        assert f"task file {task} of step 's' cannot be read" in failed["reason"]
        assert not (run.run_dir / repair.REPAIR_FILENAME).exists()
    output = capsys.readouterr()
    assert repair.REPAIR_PENDING not in output.out
    assert "Traceback" not in output.out + output.err


def _link_out(path: Path, target: Path) -> Callable[[], None]:
    """Replace a file with a link to a copy of it at ``target``.

    Returns:
        A call that puts the file back.
    """
    content = path.read_bytes() if path.exists() else b""
    target.write_bytes(content)
    path.unlink(missing_ok=True)
    path.symlink_to(target)

    def mend() -> None:
        assert target.read_bytes() == content
        path.unlink()
        path.write_bytes(content)

    return mend


@pytest.mark.parametrize(
    ("linked", "cause", "ticks"),
    [
        (Path("rd/s-task-r1.log"), "cannot append to", 2),
        (Path("rd/s-task-r0.md"), "path escapes run directory", 1),
        (
            rotation_file(Path(), "rk").with_suffix(".lock"),
            "rotation: cannot open",
            1,
        ),
    ],
    ids=["run-log", "older-task-file", "rotation-lock"],
)
def test_a_link_the_engine_refuses_stops_the_resume_at_once(
    build: Any,
    tmp_path: Path,
    monkeypatch: Any,
    linked: Path,
    cause: str,
    ticks: int,
) -> None:
    """No retry can change the answer, so the first resume exits 2."""
    run = _crashed_after_signal(build, tmp_path)
    _stub_cli(run, monkeypatch)
    mend = _link_out(tmp_path / linked, tmp_path / "outside")

    for _ in range(2):
        assert execute(run, _args()) == EXIT_CONFIG
        failed = json.loads((run.run_dir / "result.json").read_text())
        assert cause in failed["reason"]
        assert not (run.run_dir / repair.REPAIR_FILENAME).exists()

    mend()
    # A link met after the journal is written heals in one tick: the replay ends it.
    assert [execute(run, _args()) for _ in range(ticks)] == [EXIT_OK] * ticks
    assert json.loads((run.run_dir / "run.json").read_text())["state"] == "completed"
    assert ledger_of(run.run_dir)["steps"]["s"]["via"] == "auto-repair"


@pytest.mark.parametrize(
    ("change", "stops"),
    [
        ({}, True),
        ({"status": "pending"}, True),
        ({"evidence": {"task_sha256": "another invocation"}}, False),
        ({"step": "other"}, False),
        ({"attempts": True}, False),
        ({"attempts": "2"}, False),
        ({"attempts": -5}, False),
    ],
)
def test_only_attempts_for_the_same_invocation_count(
    build: Any,
    tmp_path: Path,
    monkeypatch: Any,
    change: dict[str, Any],
    stops: bool,
) -> None:
    """A crashed attempt counts; another invocation or a bad count starts at one."""
    run = _crashed_after_signal(build, tmp_path)
    snapshot = _snapshot("s")
    marker = {
        "status": "failed",
        "step": "s",
        "evidence": {"task_sha256": snapshot["task_sha256"]},
        "attempts": repair.MAX_ATTEMPTS - 1,
    }
    path = run.run_dir / repair.REPAIR_FILENAME
    path.write_text(json.dumps(marker | change))

    def refuse(*_: Any, **__: Any) -> None:
        raise Fail("injected: repair cannot complete")

    monkeypatch.setattr(repair, "mark_done", refuse)

    if stops:
        with pytest.raises(Fail, match="attempt 3: injected"):
            drive(run, run.pipe, _forbid_harness, resumed=snapshot)
    else:
        outcome = drive(run, run.pipe, _forbid_harness, resumed=snapshot)
        assert outcome["state"] == repair.REPAIR_PENDING
        assert json.loads(path.read_text())["attempts"] == 1
