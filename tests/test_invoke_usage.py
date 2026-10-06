# Copyright 2026 Agent Memoir Developers (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Usage telemetry never changes a step's verdict, including on failure."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from glide.errors import Fail
from glide.harness.launch import Launch
from glide.harness.registry import HarnessRef
from glide.harness.usage import CallUsage, Usage


def _patch_invoke(
    monkeypatch: pytest.MonkeyPatch, cli: str, usage: Usage
) -> dict[str, object]:
    """Stub the invoke boundary so no CLI ever spawns."""
    import glide.harness.registry as registry
    import glide.invoke as invoke_mod

    seen: dict[str, object] = {}

    def fake_ensure_path() -> None:
        return None

    def fake_resolve(harness: str) -> HarnessRef:
        return HarnessRef(cli, None, "m", None)

    def fake_probe(model: str, effort: str | None) -> str | None:
        return None

    def fake_banner(
        cli_name: str,
        harness: str,
        task_path: Path,
        log_path: Path,
        skipped: list[tuple[str, str]] | None = None,
    ) -> None:
        return None

    def fake_build(ref: HarnessRef, pointer: str, **kwargs: object) -> Launch:
        seen["session_name"] = kwargs.get("session_name")
        seen["cmd"] = ["fake", pointer]
        return Launch(cmd=["fake", pointer])

    def fake_read(
        cli_name: str, cwd: Path, since: float, session_name: str | None = None
    ) -> Usage:
        return usage

    monkeypatch.setattr(registry, "ensure_harness_path", fake_ensure_path)
    monkeypatch.setattr(invoke_mod, "resolve_harness", fake_resolve)
    monkeypatch.setattr(invoke_mod, "cmd_probe_problem", fake_probe)
    monkeypatch.setattr(invoke_mod, "banner", fake_banner)
    monkeypatch.setattr(invoke_mod, "build_launch", fake_build)
    import glide.harness.usage_read as reader

    monkeypatch.setattr(reader, "read_usage", fake_read)
    return seen


def _failed_run(
    cmd: list[str],
    log_path: Path,
    when: list[str] | None,
    nonce: str | None,
    *,
    cwd: str | None = None,
    env: dict[str, str] | None = None,
    autosubmit: bool = False,
    reminder: dict[str, Any] | None = None,
    out_fd: int | None = None,
) -> tuple[str, int, dict[str, Any]]:
    """Pretend the harness exited nonzero with no signal."""
    return ("out", 1, {})


def _never_done(
    text: str, when: Sequence[str] | None, nonce: str | None = None
) -> bool:
    """Pretend no completion signal is visible."""
    return False


def _always_done(
    text: str, when: Sequence[str] | None, nonce: str | None = None
) -> bool:
    """Pretend a completion signal is visible."""
    return True


def _succeeded_run(
    cmd: list[str],
    log_path: Path,
    when: list[str] | None,
    nonce: str | None,
    *,
    cwd: str | None = None,
    env: dict[str, str] | None = None,
    autosubmit: bool = False,
    reminder: dict[str, Any] | None = None,
    out_fd: int | None = None,
) -> tuple[str, int, dict[str, Any]]:
    """Pretend the harness exited zero with a signal in the log."""
    return ("out SIGNAL", 0, {})


class TestFailedStepUsage:
    """Spend on a failed attempt is written, even though the step fails."""

    def test_failure_still_writes_the_usage_file(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A nonzero exit without a signal raises, but the spend stays on disk."""
        import glide.invoke as invoke_mod

        usage = Usage((CallUsage(input_tokens=10, cached_read=90),))
        _patch_invoke(monkeypatch, "opencode", usage)
        monkeypatch.setattr(invoke_mod, "run_attached", _failed_run)
        monkeypatch.setattr(invoke_mod, "log_done", _never_done)
        task = tmp_path / "s-task-r1.md"
        task.write_text("task", encoding="utf-8")
        with pytest.raises(Fail):
            invoke_mod.invoke(
                "opencode:m",
                task,
                tmp_path / "s.log",
                sid="s",
                run_dir=tmp_path,
                repo=tmp_path,
            )
        lines = (tmp_path / "s-usage-r1.jsonl").read_text(encoding="utf-8").splitlines()
        assert len(lines) == 1

    def test_cmd_failure_labels_the_session(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The failed cmd attempt still carries its ``-n`` label."""
        import glide.invoke as invoke_mod

        usage = Usage((CallUsage(input_tokens=1),))
        seen = _patch_invoke(monkeypatch, "cmd", usage)
        monkeypatch.setattr(invoke_mod, "run_attached", _failed_run)
        monkeypatch.setattr(invoke_mod, "log_done", _never_done)
        task = tmp_path / "s-task-r2.md"
        task.write_text("task", encoding="utf-8")
        with pytest.raises(Fail):
            invoke_mod.invoke(
                "cmd:m",
                task,
                tmp_path / "s.log",
                sid="s",
                run_dir=tmp_path,
                repo=tmp_path,
            )
        assert isinstance(seen.get("session_name"), str)
        assert str(seen["session_name"]).startswith("glide-s-r2-")


class TestHermesUsageFile:
    """An unsupported usage record never clears the CLI-produced path."""

    def test_hermes_keeps_its_usage_file(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The event still names the hermes report after the merge."""
        import glide.invoke as invoke_mod

        _patch_invoke(monkeypatch, "hermes", Usage())
        monkeypatch.setattr(invoke_mod, "run_attached", _succeeded_run)
        monkeypatch.setattr(invoke_mod, "log_done", _always_done)
        task = tmp_path / "s-task-r1.md"
        task.write_text("task", encoding="utf-8")
        _, meta = invoke_mod.invoke(
            "hermes:m",
            task,
            tmp_path / "s.log",
            sid="s",
            run_dir=tmp_path,
            repo=tmp_path,
        )
        assert meta["usage"] == "unsupported"
        assert str(meta["usage_file"]).endswith("s-usage-r1.json")
