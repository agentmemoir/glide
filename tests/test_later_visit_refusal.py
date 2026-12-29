# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A start at another step is refused before it changes anything.

Source: ``glide/runprep.py`` (``load_resume``). Regression tests for glide issue #264.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from glide.cliparse import EXIT_CONFIG, EXIT_INTERRUPTED
from glide.run import Run
from test_later_visit_artifact import CHAIN, _tick


def _files(root: Path) -> dict[str, bytes]:
    """Read every file of the run directory, and of any archive beside it."""
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in root.glob("rd*/**/*")
        if path.is_file()
    }


@pytest.mark.parametrize("journal", [False, True], ids=["interrupted", "journal"])
@pytest.mark.parametrize("fresh", [False, True], ids=["resume", "fresh"])
@pytest.mark.parametrize("from_step", ["a", "c"], ids=["earlier", "later"])
def test_another_step_is_refused_before_the_run_changes(
    build: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    from_step: str,
    fresh: bool,
    journal: bool,
) -> None:
    """Only ``b``, the step ``resume.json`` names, may differ from its record."""

    def stop(*_: Any, **__: Any) -> None:
        raise KeyboardInterrupt

    _tick(build, tmp_path, monkeypatch, CHAIN)
    with monkeypatch.context() as patch:
        if journal:
            patch.setattr("glide.routelog.apply_pending", stop)
        later = _tick(
            build,
            tmp_path,
            monkeypatch,
            CHAIN,
            writes={"b": "partial"},
            answers={} if journal else {"b": None},
            from_step="b",
        )
    assert later[:2] == (EXIT_INTERRUPTED, ["b"])
    before = _files(tmp_path)
    assert {"rd/result.json", "rd/harnesses.json"} <= set(before)
    assert ("rd/.pending-commit.json" in before) is journal

    points: list[str] = []

    def record(_run: Run, point: str, **_: Any) -> None:
        points.append(point)

    with monkeypatch.context() as patch:
        patch.setattr(Run, "hook", record)
        code, ran, _ = _tick(
            build,
            tmp_path,
            monkeypatch,
            CHAIN,
            from_step=from_step,
            fresh=fresh,
        )

    assert (code, ran, points) == (EXIT_CONFIG, [], [])
    assert _files(tmp_path) == before
    # The run is not trapped: a plain resume goes on, past a recorded journal.
    assert _tick(build, tmp_path, monkeypatch, CHAIN)[1] == (
        ["c"] if journal else ["b", "c"]
    )
