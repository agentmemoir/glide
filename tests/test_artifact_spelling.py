# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Two spellings of one artifact path name one file.

Source: `glide/scratch.py` (`_clean_step_scratch`) and `glide/ledger.py`
(`verify_ledger`).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from conftest import resume_of
from glide.cliparse import EXIT_INTERRUPTED, EXIT_TERMINAL
from steps import edge_step, one_step
from test_later_visit_artifact import REPORT, _tick

# `sub` is a folder and `link.txt` a link to the report. `Report.txt` names the
# report too on a filesystem that ignores case, and another file elsewhere.
SPELLINGS = [
    REPORT,
    f"./{REPORT}",
    f"sub/../{REPORT}",
    "link.txt",
    REPORT.capitalize(),
]


@pytest.fixture
def run_dir(tmp_path: Path) -> Path:
    """Return the run directory, with the folder and link the spellings need."""
    path = tmp_path / "rd"
    (path / "sub").mkdir(parents=True)
    (path / "link.txt").symlink_to(REPORT)
    return path


def _shared(first: str, second: dict[str, Any]) -> dict[str, Any]:
    """Return two steps: `p` requires `first`, then `s` ends blocked."""
    return {
        "p": {**edge_step(P_DONE="s"), "require_file": first},
        "s": one_step(end="blocked", **second),
    }


@pytest.mark.parametrize("kind", ["require_file", "snapshot.to"])
@pytest.mark.parametrize(
    "first, second",
    [(REPORT, name) for name in SPELLINGS] + [(f"./{REPORT}", REPORT)],
)
def test_a_step_run_again_from_scratch_keeps_a_pinned_file(
    build: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_dir: Path,
    kind: str,
    first: str,
    second: str,
) -> None:
    """The task of `s` changed, so its files go, but not the one `p` pins."""
    owned: dict[str, Any] = {"require_file": second}
    if kind == "snapshot.to":
        owned = {"snapshot": {"from": "draft.txt", "to": second}}
    steps = _shared(first, owned)
    started = _tick(
        build, tmp_path, monkeypatch, steps, writes={"s": "p done"}, answers={"s": None}
    )
    assert started[:2] == (EXIT_INTERRUPTED, ["p", "s"])
    (run_dir / str(resume_of(run_dir)["task_file"])).write_text("edited")

    code, ran, _ = _tick(build, tmp_path, monkeypatch, steps, keep=True)

    assert (run_dir / REPORT).read_text() == "p done"
    assert (code, ran) == (EXIT_TERMINAL, ["s"])


@pytest.mark.parametrize("name", SPELLINGS)
@pytest.mark.parametrize("signal", ["S_DONE", None], ids=["done", "interrupted"])
def test_a_shared_file_resumes_under_any_spelling(
    build: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_dir: Path,
    signal: str | None,
    name: str,
) -> None:
    """`s` rewrote the file `p` pinned, and finished or not."""
    steps = _shared(REPORT, {"require_file": name})
    _tick(build, tmp_path, monkeypatch, steps, answers={"s": signal})

    code, ran, _ = _tick(build, tmp_path, monkeypatch, steps)

    assert (code, ran) == (EXIT_TERMINAL, ["s"])


@pytest.mark.parametrize("name", SPELLINGS[:-1])
def test_a_snapshot_source_is_exempt_under_any_spelling(
    build: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_dir: Path,
    name: str,
) -> None:
    """`s` revises its `snapshot.from` in place, so `p` does not pin it."""
    steps = _shared(REPORT, {"snapshot": {"from": name, "to": "before.txt"}})
    _tick(build, tmp_path, monkeypatch, steps)
    (run_dir / REPORT).write_text("revised")

    code, ran, _ = _tick(build, tmp_path, monkeypatch, steps)

    assert (code, ran) == (EXIT_TERMINAL, ["s"])
