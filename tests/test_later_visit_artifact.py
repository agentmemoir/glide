# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A later visit of a step may rewrite the file its recorded visit pinned.

Source: ``glide/ledger.py`` (``verify_ledger``). Regression tests for glide issue #264.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from builders import ledger_of, stub_invoke
from conftest import run_args, stub_engine
from glide.cliparse import EXIT_CONFIG, EXIT_INTERRUPTED, EXIT_OK, EXIT_TERMINAL
from glide.jsonio import sha_file
from glide.runner_app import execute
from steps import edge_step, one_step
from test_authority import build_run

REPORT = "report.txt"

# `s` ends blocked, so each start after the first one visits it again.
STEPS = {"s": one_step(require_file=REPORT, end="blocked")}


def _tick(
    build: Any,
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
    steps: dict[str, Any] = STEPS,
    writes: dict[str, str | None] | None = None,
    answers: dict[str, str | None] | None = None,
    **args: Any,
) -> tuple[int, list[str], Path]:
    """Run one ``glide run``, with a fresh stub harness.

    Args:
        writes: Step id to the text it leaves in its file; ``None`` removes it.
        answers: Step id to its signal; ``None`` interrupts the run instead.

    Returns:
        The exit code, the steps a harness ran for, and the run directory.
    """
    run = build_run(build, steps, root, ends=["completed", "blocked"])
    stub_engine(monkeypatch)
    ran: list[str] = []

    def invoke(*call: Any, **kwargs: Any) -> Any:
        """Leave the step's file, then signal or interrupt."""
        step = str(kwargs["sid"])
        ran.append(step)
        required = steps[step].get("require_file")
        if required:
            report = run.run_dir / required
            text = (writes or {}).get(step, f"{step} done")
            report.unlink() if text is None else report.write_text(text)
        signal = (answers or {}).get(step, f"{step.upper()}_DONE")
        if signal is None:
            raise KeyboardInterrupt
        return stub_invoke({step: signal})(*call, **kwargs)

    monkeypatch.setattr("glide.invoke.invoke", invoke)
    return execute(run, run_args(**args)), ran, run.run_dir


@pytest.mark.parametrize(
    "text, signal, code",
    [
        ("partial", None, EXIT_INTERRUPTED),
        (None, None, EXIT_INTERRUPTED),
        ("partial", "S_BLOCKED", EXIT_TERMINAL),
    ],
    ids=["interrupted", "interrupted-removed", "blocked"],
)
@pytest.mark.parametrize("from_step", [None, "s"])
def test_a_resume_after_an_unfinished_later_visit_runs_the_step_again(
    build: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    text: str | None,
    signal: str | None,
    code: int,
    from_step: str | None,
) -> None:
    """The later visit left another file than the one the ledger pins."""
    _tick(build, tmp_path, monkeypatch)
    later = _tick(
        build, tmp_path, monkeypatch, writes={"s": text}, answers={"s": signal}
    )
    assert later[:2] == (code, ["s"])

    code, ran, run_dir = _tick(
        build, tmp_path, monkeypatch, writes={"s": "new"}, from_step=from_step
    )

    assert (code, ran) == (EXIT_TERMINAL, ["s"])
    entry = ledger_of(run_dir)["steps"]["s"]
    assert entry["visits"] == 3
    assert entry["artifacts"][REPORT]["sha256"] == sha_file(run_dir / REPORT)


def test_mark_done_records_an_unfinished_later_visit(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The operator's signal pins the file the later visit left."""
    _tick(build, tmp_path, monkeypatch)
    _tick(build, tmp_path, monkeypatch, writes={"s": "new"}, answers={"s": None})

    code, ran, run_dir = _tick(build, tmp_path, monkeypatch, mark_done=["s", "S_DONE"])

    assert (code, ran) == (EXIT_TERMINAL, [])
    entry = ledger_of(run_dir)["steps"]["s"]
    assert entry["artifacts"][REPORT]["sha256"] == sha_file(run_dir / REPORT)


@pytest.mark.parametrize(
    "boundary, ticks",
    [
        ("glide.router.commit", [EXIT_OK, EXIT_TERMINAL]),
        ("glide.routelog.apply_pending", [EXIT_TERMINAL]),
    ],
    ids=["repair", "journal"],
)
def test_a_crash_before_the_later_record_keeps_the_finished_work(
    build: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    boundary: str,
    ticks: list[int],
) -> None:
    """The later visit signalled; a resume records it without a new harness."""

    def stop(*_: Any, **__: Any) -> None:
        raise KeyboardInterrupt

    _tick(build, tmp_path, monkeypatch)
    with monkeypatch.context() as patch:
        patch.setattr(boundary, stop)
        _tick(build, tmp_path, monkeypatch, writes={"s": "new"})

    run_dir = tmp_path / "rd"
    for expected in ticks:
        code, ran, _ = _tick(build, tmp_path, monkeypatch)
        assert (code, ran) == (expected, [])

    entry = ledger_of(run_dir)["steps"]["s"]
    assert entry["visits"] == 2
    assert entry["artifacts"][REPORT]["sha256"] == sha_file(run_dir / REPORT)


def test_another_step_can_be_named_after_an_unfinished_later_visit(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``--from-step`` goes back to `p` while the later visit of `s` is open."""
    steps = {"p": edge_step(P_DONE="s"), **STEPS}
    _tick(build, tmp_path, monkeypatch, steps)
    _tick(
        build,
        tmp_path,
        monkeypatch,
        steps,
        writes={"s": "partial"},
        answers={"s": "S_BLOCKED"},
    )

    code, ran, _ = _tick(build, tmp_path, monkeypatch, steps, from_step="p")

    assert (code, ran) == (EXIT_TERMINAL, ["p", "s"])


@pytest.mark.parametrize("text", ["edited", None], ids=["changed", "removed"])
@pytest.mark.parametrize("visits_recorded", [True, False])
def test_a_changed_file_is_refused_with_no_later_visit(
    build: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    text: str | None,
    visits_recorded: bool,
) -> None:
    """Nothing the engine started can have touched the file.

    An entry with no visit count cannot show a later visit, so it stays pinned.
    """
    run_dir = _tick(build, tmp_path, monkeypatch)[2]
    if not visits_recorded:
        ledger = ledger_of(run_dir)
        del ledger["steps"]["s"]["visits"]
        (run_dir / "ledger.json").write_text(json.dumps(ledger))
    report = run_dir / REPORT
    report.unlink() if text is None else report.write_text(text)
    capsys.readouterr()

    code, ran, _ = _tick(build, tmp_path, monkeypatch)

    assert (code, ran) == (EXIT_CONFIG, [])
    assert f"step s artifact {REPORT}" in capsys.readouterr().out


@pytest.mark.parametrize(
    "changed, named",
    [("first.txt", "step p artifact"), ("report.before.txt", "step s artifact")],
    ids=["another-step", "snapshot-backup"],
)
def test_a_later_visit_exempts_only_the_file_its_step_writes(
    build: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    changed: str,
    named: str,
) -> None:
    """The other pins still hold while the later visit of `s` is open."""
    steps = {
        "p": {**edge_step(P_DONE="s"), "require_file": "first.txt"},
        "s": {
            **STEPS["s"],
            "snapshot": {"from": "first.copy.txt", "to": "report.before.txt"},
        },
    }
    run_dir = tmp_path / "rd"
    run_dir.mkdir()
    (run_dir / "first.copy.txt").write_text("source")
    _tick(build, tmp_path, monkeypatch, steps)
    _tick(build, tmp_path, monkeypatch, steps, answers={"s": "S_BLOCKED"})
    (run_dir / changed).write_text("edited")
    capsys.readouterr()

    code, ran, _ = _tick(build, tmp_path, monkeypatch, steps)

    assert (code, ran) == (EXIT_CONFIG, [])
    assert f"{named} {changed} changed" in capsys.readouterr().out
