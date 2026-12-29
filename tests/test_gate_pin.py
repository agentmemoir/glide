# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The ledger reads an artifact through the path the routing gate resolved.

Source: `glide/ledger.py` (`note_completion`, `_verify_artifacts`) and
`glide/render.py` (`resume_frame`). Regression tests for glide issue #310.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from builders import ledger_of
from glide.cliparse import EXIT_CONFIG, EXIT_INTERRUPTED, EXIT_TERMINAL
from glide.jsonio import sha_file
from steps import edge_step, one_step
from test_later_visit_artifact import REPORT, _tick

# No `gone` folder exists: the gate accepts this path, the OS cannot open it.
THROUGH_GONE = f"gone/../{REPORT}"


@pytest.fixture
def run_dir(tmp_path: Path) -> Path:
    """Return the run directory, with the report already in it."""
    path = tmp_path / "rd"
    path.mkdir()
    (path / REPORT).write_text("done")
    return path


@pytest.mark.parametrize(
    "owned, declared, name",
    [
        ({"require_file": THROUGH_GONE}, THROUGH_GONE, REPORT),
        (
            {"snapshot": {"from": REPORT, "to": "gone/../before.txt"}},
            "gone/../before.txt",
            "before.txt",
        ),
    ],
    ids=["require_file", "snapshot.to"],
)
def test_a_file_through_a_missing_folder_is_pinned(
    build: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    run_dir: Path,
    owned: dict[str, Any],
    declared: str,
    name: str,
) -> None:
    """The pin keeps the declared key, holds while unchanged, and sees a change."""
    steps = {"p": {**edge_step(P_DONE="s"), **owned}, "s": one_step(end="blocked")}
    done = _tick(build, tmp_path, monkeypatch, steps, keep=True)
    assert done[:2] == (EXIT_TERMINAL, ["p", "s"])
    assert ledger_of(run_dir)["steps"]["p"]["artifacts"] == {
        declared: {"bytes": 4, "sha256": sha_file(run_dir / name)}
    }

    code, ran, _ = _tick(build, tmp_path, monkeypatch, steps, keep=True)
    assert (code, ran) == (EXIT_TERMINAL, ["s"])

    (run_dir / name).write_text("edited")
    capsys.readouterr()
    code, ran, _ = _tick(build, tmp_path, monkeypatch, steps, keep=True)

    assert (code, ran) == (EXIT_CONFIG, [])
    assert f"step p artifact {declared} changed" in capsys.readouterr().out


def test_the_resume_prompt_finds_a_file_through_a_missing_folder(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, run_dir: Path
) -> None:
    """A re-attempt is told to build on the file the gate would accept."""
    steps = {"s": one_step(require_file=THROUGH_GONE)}
    started = _tick(build, tmp_path, monkeypatch, steps, answers={"s": None}, keep=True)
    assert started[:2] == (EXIT_INTERRUPTED, ["s"])

    _tick(build, tmp_path, monkeypatch, steps, keep=True)

    prompt = next(run_dir.glob("s-resume-r*.md")).read_text()
    assert f"Expected artifact {THROUGH_GONE}: PRESENT (4 bytes)" in prompt
