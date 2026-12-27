# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A run root keeps its guard and its rotation when the checkouts differ.

Sources: ``glide/rundir.py``, ``glide/cli.py``. Regression tests for glide issue #261:
a ``--repo`` that names no folder skipped the git-checkout refusal, and each linked
worktree's own copy of a pipeline started rotation again.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from builders import HARNESS_A, HARNESS_B, write_stage
from conftest import stub_engine
from glide.cli import main
from glide.cliparse import EXIT_CONFIG, EXIT_OK
from steps import one_step


@pytest.fixture(autouse=True)
def seen(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Stub the harness, and return the list of the harnesses launched."""
    return stub_engine(monkeypatch)


def pipeline(build: Any, run_dir: str) -> Path:
    """Build a one-step pipeline that rotates across two harnesses."""
    path: Path = build(
        {"s": one_step()},
        run_dir=run_dir,
        inputs={"n": 1},
        extra="state_dir: 'state'\n",
    )
    write_stage(
        path.parent / "stages",
        "s.md",
        harnesses=[HARNESS_A, HARNESS_B],
        placeholders=["X"],
    )
    return path


@pytest.mark.parametrize(
    ("run_dir", "repo", "named"),
    [
        ("other", "gone", "must not be a git checkout"),
        ("other", "other/gone", "must not hold the repository"),
    ],
)
def test_a_repository_that_is_not_there_skips_no_refusal(
    build: Any,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    run_dir: str,
    repo: str,
    named: str,
) -> None:
    """``--fresh`` would move the checkout, its ``.git`` included."""
    root = tmp_path / "main"
    checkout = root / "other"
    (checkout / ".git").mkdir(parents=True)
    (checkout / "run.json").write_text("{}")
    argv = ["run", "--pipeline", str(pipeline(build, run_dir)), "--fresh"]
    argv += ["--repo", str(root / repo), "--run-root", str(root)]

    assert main(argv) == EXIT_CONFIG

    assert named in json.loads(capsys.readouterr().out)["error"]
    assert sorted(path.name for path in checkout.iterdir()) == [".git", "run.json"]
    assert [path.name for path in root.iterdir()] == ["other"]


def test_the_copies_of_one_pipeline_share_the_rotation(
    build: Any, tmp_path: Path, seen: list[str]
) -> None:
    """The main checkout and each linked worktree count the same executions."""
    source = pipeline(build, "runs/{n}").parent
    main_checkout = tmp_path / "main"
    checkouts = [main_checkout, tmp_path / "one", tmp_path / "two"]
    for number, checkout in enumerate(checkouts):
        shutil.copytree(source, checkout / "wf")
        argv = ["run", "--pipeline", str(checkout / "wf" / "pipeline.yaml")]
        argv += ["--repo", str(checkout), "--input", f"n={number}"]
        if checkout != main_checkout:
            argv += ["--run-root", str(main_checkout)]
        assert main(argv) == EXIT_OK

    assert seen == [HARNESS_A, HARNESS_B, HARNESS_A]
