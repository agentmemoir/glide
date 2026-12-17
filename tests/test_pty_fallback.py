# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A pty setup failure falls back to a plain spawn, before any child starts.

Source: `glide/ptyrun.py` (`run_attached`), `glide/ptysession.py` (`spawn`).
"""

from __future__ import annotations

import io
import sys
from pathlib import Path
from typing import Any

import pytest

from glide import ptyrun, ptysession


class _Tty(io.StringIO):
    """A stream that reports itself as a terminal."""

    def isatty(self) -> bool:
        return True


def test_pty_setup_failure_falls_back_to_plain_spawn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A PtyUnavailable from spawn degrades to run_plain instead of escaping."""
    monkeypatch.setattr(ptyrun, "HAVE_PTY", True)
    monkeypatch.setattr(sys, "stdin", _Tty())
    monkeypatch.setattr(sys, "stdout", _Tty())

    def refuse(*_: Any, **__: Any) -> None:
        raise ptysession.PtyUnavailable("openpty failed: injected")

    plain_calls: list[list[str]] = []

    def plain(cmd: list[str], *_: Any) -> tuple[str, int, dict[str, Any]]:
        plain_calls.append(cmd)
        return "text", 0, {}

    monkeypatch.setattr(ptyrun, "stdin_fd", lambda: 0)
    monkeypatch.setattr(ptyrun, "spawn", refuse)
    monkeypatch.setattr(ptyrun, "run_plain", plain)

    _text, code, info = ptyrun.run_attached(["harness"], tmp_path / "s.log", None, None)

    assert plain_calls == [["harness"]]
    assert info["attach"] == ptyrun.MODE_PLAIN
    assert code == 0
