# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Two steps may require one file; its latest completion pins it.

Source: ``glide/ledger.py`` (``verify_ledger``). Regression tests for glide issue #279.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from builders import ledger_of
from glide.cliparse import EXIT_CONFIG, EXIT_INTERRUPTED, EXIT_OK, EXIT_TERMINAL
from glide.jsonio import sha_file
from steps import edge_step, one_step
from test_later_visit_artifact import REPORT, _tick

# `p` leads to `s`, or past it to `q`. `s` and `q` end blocked, so a later start
# goes on from them.
SHARED = {
    "p": {**edge_step(P_DONE="s", P_APPROVED="q"), "require_file": REPORT},
    "s": one_step(require_file=REPORT, end="blocked"),
    "q": one_step(end="blocked"),
}


@pytest.mark.parametrize("name", [REPORT, f"./{REPORT}"], ids=["same", "dotted"])
@pytest.mark.parametrize(
    "args, started",
    [
        ({}, ["s"]),
        ({"from_step": "s"}, ["s"]),
        ({"from_step": "p"}, ["p", "s"]),
        ({"mark_done": ["s", "S_DONE"]}, []),
    ],
    ids=["plain", "from-step-second", "from-step-first", "mark-done"],
)
def test_a_run_whose_steps_share_a_file_resumes(
    build: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    args: dict[str, Any],
    started: list[str],
    name: str,
) -> None:
    """Both steps completed, and the second one rewrote the file of the first."""
    steps = {**SHARED, "s": one_step(require_file=name, end="blocked")}
    first = _tick(build, tmp_path, monkeypatch, steps)
    assert first[:2] == (EXIT_TERMINAL, ["p", "s"])

    code, ran, _ = _tick(build, tmp_path, monkeypatch, steps, **args)

    assert (code, ran) == (EXIT_TERMINAL, started)


@pytest.mark.parametrize(
    "args",
    [{}, {"from_step": "s"}, {"from_step": "p"}, {"mark_done": ["s", "S_DONE"]}],
    ids=["plain", "from-step-second", "from-step-first", "mark-done"],
)
@pytest.mark.parametrize(
    "text", ["edited", "p done", None], ids=["edited", "earlier-content", "removed"]
)
def test_a_hand_edit_of_a_shared_file_is_refused(
    build: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    args: dict[str, Any],
    text: str | None,
) -> None:
    """The latest completion holds the content, not an earlier one."""
    run_dir = _tick(build, tmp_path, monkeypatch, SHARED)[2]
    report = run_dir / REPORT
    report.unlink() if text is None else report.write_text(text)
    capsys.readouterr()

    code, ran, _ = _tick(build, tmp_path, monkeypatch, SHARED, **args)

    assert (code, ran) == (EXIT_CONFIG, [])
    assert f"step s artifact {REPORT}" in capsys.readouterr().out


def test_a_step_that_completes_again_pins_the_shared_file(
    build: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """`p` completed first, then again after `s`: its new record counts."""
    _tick(build, tmp_path, monkeypatch, SHARED)
    code, ran, run_dir = _tick(
        build,
        tmp_path,
        monkeypatch,
        SHARED,
        writes={"p": "p again"},
        answers={"p": "P_APPROVED"},
        from_step="p",
    )
    assert (code, ran) == (EXIT_TERMINAL, ["p", "q"])
    (run_dir / REPORT).write_text("s done")
    capsys.readouterr()

    assert _tick(build, tmp_path, monkeypatch, SHARED)[:2] == (EXIT_CONFIG, [])
    assert f"step p artifact {REPORT} changed" in capsys.readouterr().out

    (run_dir / REPORT).write_text("p again")
    assert _tick(build, tmp_path, monkeypatch, SHARED)[:2] == (EXIT_TERMINAL, ["q"])


@pytest.mark.parametrize(
    "signal, code, args, started",
    [
        (None, EXIT_INTERRUPTED, {}, ["s"]),
        ("S_BLOCKED", EXIT_TERMINAL, {}, ["s"]),
        ("S_BLOCKED", EXIT_TERMINAL, {"from_step": "s"}, ["s"]),
        ("S_BLOCKED", EXIT_TERMINAL, {"mark_done": ["s", "S_DONE"]}, []),
    ],
    ids=["interrupted", "plain", "from-step", "mark-done"],
)
def test_an_unfinished_first_visit_that_rewrote_a_shared_file_goes_on(
    build: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    signal: str | None,
    code: int,
    args: dict[str, Any],
    started: list[str],
) -> None:
    """`s` has no record yet, and it rewrote the file `p` pinned."""
    first = _tick(
        build,
        tmp_path,
        monkeypatch,
        SHARED,
        writes={"s": "partial"},
        answers={"s": signal},
    )
    assert first[:2] == (code, ["p", "s"])

    later, ran, _ = _tick(build, tmp_path, monkeypatch, SHARED, **args)

    assert (later, ran) == (EXIT_TERMINAL, started)


@pytest.mark.parametrize(
    "boundary, ticks",
    [
        ("glide.router.commit", [EXIT_OK, EXIT_TERMINAL]),
        ("glide.routelog.apply_pending", [EXIT_TERMINAL]),
    ],
    ids=["repair", "journal"],
)
def test_a_crash_before_the_second_record_keeps_the_finished_work(
    build: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    boundary: str,
    ticks: list[int],
) -> None:
    """`s` rewrote the shared file and signalled; a resume records it."""

    def stop(*_: Any, **__: Any) -> None:
        raise KeyboardInterrupt

    _tick(build, tmp_path, monkeypatch, SHARED, answers={"s": None})
    with monkeypatch.context() as patch:
        patch.setattr(boundary, stop)
        _tick(build, tmp_path, monkeypatch, SHARED, writes={"s": "new"})

    run_dir = tmp_path / "rd"
    for expected in ticks:
        code, ran, _ = _tick(build, tmp_path, monkeypatch, SHARED)
        assert (code, ran) == (expected, [])

    entry = ledger_of(run_dir)["steps"]["s"]
    assert entry["artifacts"][REPORT]["sha256"] == sha_file(run_dir / REPORT)


def test_an_unfinished_rerun_of_the_earlier_step_goes_on(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`p` rewrote the file that the later record of `s` pins."""
    _tick(build, tmp_path, monkeypatch, SHARED)
    later = _tick(
        build,
        tmp_path,
        monkeypatch,
        SHARED,
        writes={"p": "partial"},
        answers={"p": None},
        from_step="p",
    )
    assert later[:2] == (EXIT_INTERRUPTED, ["p"])

    code, ran, _ = _tick(build, tmp_path, monkeypatch, SHARED)

    assert (code, ran) == (EXIT_TERMINAL, ["p", "s"])


def test_a_blocked_record_with_no_file_lifts_the_earlier_pin(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`s` removed the file and was marked blocked: no later record pins it."""
    _tick(
        build,
        tmp_path,
        monkeypatch,
        SHARED,
        writes={"s": None},
        answers={"s": "S_BLOCKED"},
    )
    _tick(build, tmp_path, monkeypatch, SHARED, mark_done=["s", "S_BLOCKED"])

    code, ran, _ = _tick(build, tmp_path, monkeypatch, SHARED)

    assert (code, ran) == (EXIT_TERMINAL, ["s"])
