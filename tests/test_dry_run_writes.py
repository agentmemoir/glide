# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A dry run writes nothing, and a dry-run flag that would write is refused.

Source: ``glide/cli.py``, ``glide/runner_app.py``. ``--dry-run`` is documented as
saving nothing and invoking nothing, but the ledger, rotation and repin
handlers ran before the dry-run check, and a failure or Ctrl-C still wrote a
``run.json`` marker or ran the ``on_interrupt`` hook.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from glide.cli import main
from glide.cliparse import EXIT_CONFIG
from glide.errors import Fail
from steps import one_step


def _recorder(seen: list[str], name: str, result: Any = None) -> Callable[..., Any]:
    """Return a stand-in that records its name when called, then returns ``result``."""

    def record(*_args: Any, **_kwargs: Any) -> Any:
        seen.append(name)
        return result

    return record


@pytest.mark.parametrize(
    "flags",
    [
        ["--reset-rotation"],
        ["--migrate-ledger"],
        ["--repin-head", "--repin-reason", "x"],
    ],
)
def test_dry_run_refuses_a_mutating_flag(
    build: Any, tmp_path: Path, flags: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The mutating handler is never reached under --dry-run."""
    touched: list[str] = []
    monkeypatch.setattr(
        "glide.cli.reset_rotation", _recorder(touched, "reset", Path("rotation.json"))
    )
    monkeypatch.setattr("glide.runner_app.migrate", _recorder(touched, "migrate", {}))
    monkeypatch.setattr("glide.headpin.repin_head", _recorder(touched, "repin", {}))
    pipe = build({"s": one_step()}, inputs={"run_number": 1})
    code = main(
        ["run", "--pipeline", str(pipe), "--repo", str(tmp_path), "--dry-run"] + flags
    )
    assert code == EXIT_CONFIG
    assert touched == []


def test_dry_run_failure_writes_no_run_marker(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    """A failed preview reports the failure and writes no marker in the run directory."""

    def refuse(*_args: Any) -> int:
        raise Fail("boom")

    monkeypatch.setattr("glide.runner_app.preview", refuse)
    pipe = build({"s": one_step()}, inputs={"run_number": 1})
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    code = main(["run", "--pipeline", str(pipe), "--repo", str(tmp_path), "--dry-run"])
    assert code == EXIT_CONFIG
    assert list(run_dir.iterdir()) == []


def test_dry_run_interrupt_runs_no_hook(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ctrl-C during a preview does not fire the on_interrupt hook."""
    fired: list[str] = []

    def interrupted(*_args: Any) -> int:
        raise KeyboardInterrupt

    monkeypatch.setattr("glide.runner_app.preview", interrupted)
    monkeypatch.setattr("glide.runner_app.on_interrupt", _recorder(fired, "hook"))
    pipe = build({"s": one_step()}, inputs={"run_number": 1})
    main(["run", "--pipeline", str(pipe), "--repo", str(tmp_path), "--dry-run"])
    assert fired == []
