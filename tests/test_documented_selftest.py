# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The ``glide selftest`` command in ``docs/adding-a-harness.md`` runs as written.

No harness CLI is needed and nothing is spent: every CLI is reported as installed,
and no process can start, so each model listing is skipped.
"""

from __future__ import annotations

import json
import shlex
import subprocess
from pathlib import Path
from typing import Any, NoReturn

import pytest

from glide.cli import main

ROOT = Path(__file__).resolve().parent.parent


def _refuse(*args: Any, **kwargs: Any) -> NoReturn:
    """Stand in for ``subprocess.Popen`` on a host with no harness CLI."""
    raise FileNotFoundError("no process starts in this test")


def _found(name: str) -> str:
    """Stand in for ``shutil.which``: every harness CLI counts as installed."""
    return f"/stub/{name}"


def test_the_documented_selftest_command_passes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    """The line a new adapter's author is told to run exits 0 and reports a pass."""
    page = (ROOT / "docs" / "adding-a-harness.md").read_text()
    [line] = [x for x in page.splitlines() if x.startswith("glide selftest ")]
    argv = shlex.split(line, comments=True)[1:]
    assert "--live" not in argv
    monkeypatch.chdir(ROOT)
    monkeypatch.setattr("glide.selftest.harness_lookup", _found)
    monkeypatch.setattr(subprocess, "Popen", _refuse)

    # --run-root keeps a saved run in this checkout out of the result.
    code = main([*argv, "--run-root", str(tmp_path)])

    report = json.loads(capsys.readouterr().out)
    assert (code, report.get("selftest")) == (0, "pass"), report
