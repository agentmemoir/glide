# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A command stopped at its deadline takes everything it started with it.

Source: `glide/procgroup.py`, "run_bounded", and the callers that give a command a
deadline: the hooks, the live probe, the model catalogs and the usage readers.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

import pytest

from glide import procgroup
from glide.errors import HookFailure
from glide.harness.catalog import listing_check
from glide.hookrun import TIMEOUT_EXIT, run_hook
from glide.hooks import resolve_hooks
from hostprobe import PROCESS_DENIAL, needs
from test_autoexit_group import process_gone, wait_gone

# A command that starts one child, says which, and waits for it.
WAITING = "sleep 300 & echo $! > child.pid; wait"

# The same child, left behind on purpose by a command that ends.
LEAVING = "sleep 300 > /dev/null 2>&1 & echo $! > child.pid"

# Modules that call `subprocess.run` themselves. They run `ps` and `git`, which end
# by themselves and leave nothing behind.
DIRECT_CALLERS = {"headpin.py", "procgroup.py", "render.py", "runprep.py"}


def _child(root: Path) -> int:
    """Return the pid the command wrote."""
    return int((root / "child.pid").read_text())


def _stop(pid: int) -> None:
    """Stop a child that a failing test left running."""
    if not process_gone(pid):
        os.kill(pid, 9)


@needs(PROCESS_DENIAL)
def test_a_recorded_hook_leaves_nothing_running(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A notification past its deadline is recorded, and its child is gone."""
    monkeypatch.setattr("glide.hookrun.HOOK_TIMEOUT_S", 1.5)
    hooks = resolve_hooks({"post_run": ["sh", "-c", WAITING]})
    record = run_hook(hooks, "post_run", {}, cwd=tmp_path)
    child = _child(tmp_path)
    try:
        assert record.exit_code == TIMEOUT_EXIT
        assert wait_gone(child), "the hook's child is still running"
    finally:
        _stop(child)


@needs(PROCESS_DENIAL)
def test_a_gating_hook_leaves_nothing_running(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A gate that is reported as stopped does no more work."""
    monkeypatch.setattr("glide.hookrun.HOOK_TIMEOUT_S", 1.5)
    hooks = resolve_hooks({"pre_step": ["sh", "-c", WAITING]})
    with pytest.raises(HookFailure, match="deadline"):
        run_hook(hooks, "pre_step", {}, cwd=tmp_path)
    child = _child(tmp_path)
    try:
        assert wait_gone(child), "the hook's child is still running"
    finally:
        _stop(child)


@needs(PROCESS_DENIAL)
def test_a_hook_that_ignores_the_first_signal_is_stopped_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A command that traps SIGTERM is killed after a short wait."""
    monkeypatch.setattr("glide.hookrun.HOOK_TIMEOUT_S", 1.5)
    script = f"trap '' TERM; {WAITING}"
    hooks = resolve_hooks({"post_run": ["sh", "-c", script]})
    run_hook(hooks, "post_run", {}, cwd=tmp_path)
    child = _child(tmp_path)
    try:
        assert wait_gone(child), "the hook's child is still running"
    finally:
        _stop(child)


@needs(PROCESS_DENIAL)
def test_an_interrupt_stops_the_running_hook(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A hook has its own session, so the engine passes the interrupt on."""

    def interrupted(*_args: object, **_kwargs: object) -> tuple[bytes, bytes]:
        pid_file = tmp_path / "child.pid"
        while not (pid_file.is_file() and pid_file.read_text().strip()):
            time.sleep(0.01)
        monkeypatch.undo()
        raise KeyboardInterrupt

    monkeypatch.setattr(subprocess.Popen, "communicate", interrupted)
    hooks = resolve_hooks({"pre_step": ["sh", "-c", WAITING]})
    with pytest.raises(KeyboardInterrupt):
        run_hook(hooks, "pre_step", {}, cwd=tmp_path)
    child = _child(tmp_path)
    try:
        assert wait_gone(child), "the hook's child is still running"
    finally:
        _stop(child)


@needs(PROCESS_DENIAL)
def test_a_finished_hook_keeps_what_it_started(tmp_path: Path) -> None:
    """A hook that ends in time may leave a process running on purpose."""
    hooks = resolve_hooks({"pre_run": ["sh", "-c", LEAVING]})
    record = run_hook(hooks, "pre_run", {}, cwd=tmp_path)
    child = _child(tmp_path)
    try:
        assert record.exit_code == 0
        assert not process_gone(child)
    finally:
        _stop(child)


@needs(PROCESS_DENIAL)
def test_a_model_listing_leaves_nothing_running(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A CLI that hangs on its listing is stopped with its children."""
    (tmp_path / "models").write_text(WAITING + "\n")
    monkeypatch.chdir(tmp_path)
    ok, _detail = listing_check("sh", "vendor/model", timeout=1.5)
    child = _child(tmp_path)
    try:
        assert ok is None
        assert wait_gone(child), "the listing's child is still running"
    finally:
        _stop(child)


def test_every_command_with_a_deadline_uses_the_same_runner() -> None:
    """No other module starts a command that could leave a child behind."""
    source = Path(procgroup.__file__).parent
    direct = {
        path.name
        for path in source.rglob("*.py")
        if "subprocess.run(" in path.read_text()
    }
    assert direct == DIRECT_CALLERS


@pytest.mark.parametrize(
    "command",
    [
        ["sh", "-c", "exit 0", "notify", "--token=EXAMPLE"],
        ["sh", "-c", "exec sleep 30", "notify", "--token=EXAMPLE"],
        ["/nonexistent/notify", "--token=EXAMPLE"],
        ["/", "--token=EXAMPLE"],
    ],
    ids=["ran", "deadline", "missing", "refused"],
)
def test_the_arguments_are_in_no_record_and_no_error(
    command: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An argument can hold a token, so only the program and a hash are kept.

    Source: hookrun.py, "An error names the program only."
    """
    monkeypatch.setattr("glide.hookrun.HOOK_TIMEOUT_S", 0.5)
    hooks = resolve_hooks({"post_run": command, "pre_step": command})
    record = run_hook(hooks, "post_run", {}, cwd=tmp_path)
    assert record.command == command[:1]
    assert "EXAMPLE" not in json.dumps(record.as_json())
    if record.error is not None:
        with pytest.raises(HookFailure) as caught:
            run_hook(hooks, "pre_step", {}, cwd=tmp_path)
        assert command[0] in str(caught.value)
        assert "EXAMPLE" not in str(caught.value)
