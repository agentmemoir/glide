# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""``glide doctor`` exits non-zero when a step has no installed harness CLI."""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from builders import BINARIES, HARNESS_A, HARNESS_B, HARNESS_C
from glide.cli import main
from steps import one_step


def _installed(*harnesses: str) -> Callable[[str], str | None]:
    """Return a stand-in for ``shutil.which`` that finds only these harnesses' CLIs."""
    binaries = {BINARIES[harness] for harness in harnesses}
    return lambda name: f"/stub/{name}" if name in binaries else None


def _overlay(tmp_path: Path, stages: dict[str, list[str]]) -> Path:
    """Write a harness overlay that replaces the listed stages' harnesses."""
    path = tmp_path / "chosen.json"
    path.write_text(json.dumps({"stages": stages}))
    return path


def test_doctor_exits_2_when_the_step_has_no_installed_harness(
    build: Any,
    monkeypatch: pytest.MonkeyPatch,
    capsys: Any,
) -> None:
    """A pipeline whose only step has no installed CLI fails the command."""
    monkeypatch.setattr("glide.selftest.harness_lookup", _installed())
    pipe = build({"s": one_step()}, inputs={"run_number": 1})
    assert main(["doctor", "--pipeline", str(pipe)]) == 2
    report = json.loads(capsys.readouterr().out)
    assert report["all_installed"] is False


def test_doctor_exits_0_when_every_step_has_an_installed_harness(
    build: Any,
    monkeypatch: pytest.MonkeyPatch,
    capsys: Any,
) -> None:
    """A pipeline whose step has its CLI installed passes the command."""
    monkeypatch.setattr("glide.selftest.harness_lookup", _installed(HARNESS_A))
    pipe = build({"s": one_step()}, inputs={"run_number": 1})
    assert main(["doctor", "--pipeline", str(pipe)]) == 0
    assert json.loads(capsys.readouterr().out)["all_installed"] is True


def test_doctor_exits_0_when_a_fallback_harness_is_installed(
    build: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: Any,
) -> None:
    """One installed harness per step is enough, even if a fallback is missing."""
    monkeypatch.setattr("glide.selftest.harness_lookup", _installed(HARNESS_A))
    pipe = build({"s": one_step()}, inputs={"run_number": 1})
    overlay = _overlay(tmp_path, {"s": [HARNESS_B, HARNESS_A]})
    args = ["doctor", "--pipeline", str(pipe), "--harness-overlay", str(overlay)]
    assert main(args) == 0
    assert json.loads(capsys.readouterr().out)["all_installed"] is False


def test_doctor_exits_2_when_no_listed_harness_of_the_step_is_installed(
    build: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: Any,
) -> None:
    """The step's own list decides, not the stage file's harness."""
    monkeypatch.setattr("glide.selftest.harness_lookup", _installed(HARNESS_A))
    pipe = build({"s": one_step()}, inputs={"run_number": 1})
    overlay = _overlay(tmp_path, {"s": [HARNESS_B, HARNESS_C]})
    args = ["doctor", "--pipeline", str(pipe), "--harness-overlay", str(overlay)]
    assert main(args) == 2
    assert json.loads(capsys.readouterr().out)["all_installed"] is False


def test_doctor_finds_a_cli_that_only_the_install_directory_holds(
    build: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`doctor` looks a CLI up the way `run` does, so `~/.opencode/bin` counts."""
    home = tmp_path / "home"
    install = home / ".opencode" / "bin"
    install.mkdir(parents=True)
    stub = install / "opencode"
    stub.write_text("#!/bin/sh\nexit 0\n")
    stub.chmod(0o755)
    if not os.access(stub, os.X_OK):
        pytest.skip("this host's temporary storage refuses execution")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    pipe = build({"s": one_step()}, inputs={"run_number": 1})
    assert main(["doctor", "--pipeline", str(pipe)]) == 0
