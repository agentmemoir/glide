# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A git command that fails is not an answer.

Sources: render.py (resume_frame), runprep.py (touched_files, assess) and
headpin.py (git_head).
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from glide.headpin import git_head
from glide.render import resume_frame
from glide.runprep import assess, touched_files
from steps import one_step
from test_authority import build_run


@pytest.fixture
def no_repo(tmp_path: Path) -> Path:
    """Return a folder where git exits non-zero, wherever the temp root is."""
    (tmp_path / ".git").write_text("gitdir: missing\n")
    return tmp_path


def test_resume_preamble_does_not_call_an_unread_tree_clean(
    build: Any, no_repo: Path
) -> None:
    run = build_run(build, {"b": one_step()}, no_repo)

    frame = resume_frame(run, "b")

    assert "Working tree state: unavailable" in frame
    assert "clean" not in frame


def test_resume_note_does_not_count_an_unread_tree_as_untouched(
    build: Any, no_repo: Path
) -> None:
    run = build_run(build, {"b": one_step()}, no_repo)

    report = assess(run, "b")

    assert touched_files(no_repo) is None
    assert report["tracked_touched"] is None
    assert report["verdict"].startswith("unknown")


def test_a_repository_with_no_commit_has_no_head(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)

    assert git_head(tmp_path) is None
