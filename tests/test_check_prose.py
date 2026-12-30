# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The prose gate lists markdown through git, and a hung git ends the gate.

Source: ``scripts/check_prose.py``.
"""

from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path
from types import ModuleType
from typing import Any, NoReturn

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_prose.py"


def _load_script() -> ModuleType:
    """Import the script as a module, because it is not part of the package."""
    spec = importlib.util.spec_from_file_location("check_prose", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_git_listing_has_a_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    """The gate cannot wait forever on git, so the listing is bounded."""
    check_prose = _load_script()
    seen: dict[str, Any] = {}

    def record(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        seen.update(kwargs)
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", record)
    assert check_prose.git_markdown_files() == []
    assert seen["timeout"] > 0


def test_a_hung_git_ends_the_gate_with_a_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A timeout stops the script with a clear message, not a traceback."""
    check_prose = _load_script()

    def hang(argv: list[str], **kwargs: Any) -> NoReturn:
        raise subprocess.TimeoutExpired(argv, kwargs.get("timeout", 0))

    monkeypatch.setattr(subprocess, "run", hang)
    with pytest.raises(SystemExit, match="git ls-files timed out after"):
        check_prose.git_markdown_files()
