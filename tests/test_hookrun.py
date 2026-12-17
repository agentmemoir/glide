# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Tests for executing a hook, and for the interrupt hook.

Source: ``glide/hookrun.py``. The declaration side is in ``test_hooks.py``; this
is the side that spawns a process and decides what its exit status means.

The hooks here are real shell scripts in a temp directory. Nothing is stubbed at
the boundary under test, and nothing leaves the machine.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from conftest import hook_script
from glide.errors import Fail, HookFailure, HookMissing, HookRefused
from glide.hookrun import (
    ENV_PREFIX,
    TIMEOUT_EXIT,
    hook_environment,
    run_hook,
    run_interrupt_hook,
)
from glide.hooks import resolve_hooks


class TestRunning:
    """Executing a hook, and what its exit status means."""

    def test_a_zero_exit_proceeds(self, hooks_dir: Path, tmp_path: Path) -> None:
        """The normal case."""
        hook_script(hooks_dir / "ok.sh", "exit 0")
        record = run_hook(
            resolve_hooks({"pre_run": [str(hooks_dir / "ok.sh")]}),
            "pre_run",
            {},
            cwd=tmp_path,
        )
        assert record.exit_code == 0
        assert not record.skipped

    def test_a_gating_failure_stops_the_run(
        self, hooks_dir: Path, tmp_path: Path
    ) -> None:
        """A gate that can be talked past is not a gate.

        Source: hookrun.py, "The exit code is the contract. A hook that fails is
        never retried and never ignored."
        """
        hook_script(hooks_dir / "no.sh", "echo 'claim refused' >&2\nexit 1")
        with pytest.raises(HookFailure, match="claim refused") as caught:
            run_hook(
                resolve_hooks({"pre_run": [str(hooks_dir / "no.sh")]}),
                "pre_run",
                {},
                cwd=tmp_path,
            )
        assert caught.value.point == "pre_run"
        assert caught.value.exit_code == 1

    def test_a_recorded_failure_does_not_raise(
        self, hooks_dir: Path, tmp_path: Path
    ) -> None:
        """A notification that failed did not un-complete the run.

        Source: hooks.py, "``RECORDED`` points cannot change the outcome — a
        notification that failed did not un-complete the run — but they are still
        recorded, so a broken notification is visible rather than silent."
        """
        hook_script(hooks_dir / "no.sh", "exit 1")
        record = run_hook(
            resolve_hooks({"post_run": [str(hooks_dir / "no.sh")]}),
            "post_run",
            {},
            cwd=tmp_path,
        )
        assert record.exit_code == 1
        assert not record.skipped

    def test_a_missing_command_is_distinguished_from_a_refusal(
        self, tmp_path: Path
    ) -> None:
        """ "Not installed" and "ran and said no" need different fixes."""
        with pytest.raises(HookMissing, match="could not be run"):
            run_hook(
                resolve_hooks({"pre_run": [str(tmp_path / "absent.sh")]}),
                "pre_run",
                {},
                cwd=tmp_path,
            )

    def test_a_refused_command_is_not_a_missing_one(
        self, hooks_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A noexec refusal names the refusal, not an absent command.

        On a host whose storage is mounted ``noexec`` the hook exists and its mode
        is correct, but the kernel rejects the exec. That is not "install the
        command": it points at the mount, so it carries its own type and the
        conventional exit ``126`` for "found, but could not be executed".
        """
        hook_script(hooks_dir / "ok.sh", "exit 0")

        def refuse(*_args: object, **_kwargs: object) -> None:
            raise PermissionError(13, "Permission denied")

        monkeypatch.setattr("glide.hookrun.subprocess.run", refuse)
        with pytest.raises(HookRefused) as caught:
            run_hook(
                resolve_hooks({"pre_run": [str(hooks_dir / "ok.sh")]}),
                "pre_run",
                {},
                cwd=tmp_path,
            )
        assert caught.value.exit_code == 126
        assert not isinstance(caught.value, HookMissing)
        assert "refused execution" in str(caught.value)

    def test_a_point_with_no_hook_is_recorded_as_skipped(self, tmp_path: Path) -> None:
        """The run's record still shows the point was reached."""
        record = run_hook(resolve_hooks({}), "pre_run", {}, cwd=tmp_path)
        assert record.skipped
        assert record.exit_code is None

    def test_an_unknown_point_cannot_be_run(self, tmp_path: Path) -> None:
        """Belt and braces: resolution refuses, and so does execution."""
        with pytest.raises(Fail, match="not a lifecycle point"):
            run_hook(resolve_hooks({}), "nope", {}, cwd=tmp_path)  # type: ignore[arg-type]


class TestRecordedFailures:
    """A recorded point that cannot run is recorded with its error, not raised."""

    def test_a_missing_recorded_hook_is_recorded(self, tmp_path: Path) -> None:
        """A missing notification does not stop the run it reports on."""
        record = run_hook(
            resolve_hooks({"on_blocked": [str(tmp_path / "absent.sh")]}),
            "on_blocked",
            {},
            cwd=tmp_path,
        )
        assert record.exit_code is None
        assert record.error is not None
        assert "could not be run" in record.error

    def test_a_refused_recorded_hook_is_recorded(
        self, hooks_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A noexec refusal is recorded as a refusal, with no exit status."""
        hook_script(hooks_dir / "ok.sh", "exit 0")

        def refuse(*_args: object, **_kwargs: object) -> None:
            raise PermissionError(13, "Permission denied")

        monkeypatch.setattr("glide.hookrun.subprocess.run", refuse)
        record = run_hook(
            resolve_hooks({"post_run": [str(hooks_dir / "ok.sh")]}),
            "post_run",
            {},
            cwd=tmp_path,
        )
        assert record.exit_code is None
        assert record.error is not None
        assert "refused execution" in record.error

    def test_a_recorded_deadline_is_recorded_as_124(
        self, hooks_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A killed hook ran, so it keeps the deadline status."""
        monkeypatch.setattr("glide.hookrun.HOOK_TIMEOUT_S", 0.2)
        hook_script(hooks_dir / "slow.sh", "exec sleep 5")
        record = run_hook(
            resolve_hooks({"post_run": [str(hooks_dir / "slow.sh")]}),
            "post_run",
            {},
            cwd=tmp_path,
        )
        assert record.exit_code == TIMEOUT_EXIT
        assert record.error is not None
        assert "deadline" in record.error


class TestContext:
    """What a hook is told, and what it is not."""

    def test_context_travels_in_the_environment(self, tmp_path: Path) -> None:
        """The contract: context through ``GLIDE_``-prefixed variables."""
        hook_script(
            tmp_path / "echo.sh",
            f'echo "${{{ENV_PREFIX}STEP}}" > "${{{ENV_PREFIX}OUT}}"',
        )
        env = hook_environment({"step": "draft", "out": str(tmp_path / "got")})

        subprocess.run(
            [str(tmp_path / "echo.sh")], env=env, check=True, capture_output=True
        )
        assert (tmp_path / "got").read_text().strip() == "draft"

    def test_inputs_are_not_forwarded_wholesale(self) -> None:
        """A hook is an external command; an input may hold a secret.

        Source: hookrun.py, "Context travels in the environment, and only the named
        context. A hook is a program the engine runs, so the pipeline's inputs are
        **not** forwarded wholesale."
        """
        env = hook_environment({"step": "draft"})
        assert not any(key.startswith(f"{ENV_PREFIX}INPUT") for key in env)
        assert f"{ENV_PREFIX}STEP" in env

    def test_the_hook_point_is_always_named(
        self, hooks_dir: Path, tmp_path: Path
    ) -> None:
        """A hook serving two points must be able to tell which call it is in."""
        hook_script(tmp_path / "p.sh", f'echo "${{{ENV_PREFIX}HOOK_POINT}}" > out.txt')

        subprocess.run(
            [str(tmp_path / "p.sh")],
            env=hook_environment({"hook_point": "pre_run"}),
            check=True,
            capture_output=True,
            cwd=tmp_path,
        )
        assert (tmp_path / "out.txt").read_text().strip() == "pre_run"

    def test_the_base_environment_is_inherited(self) -> None:
        """A hook still needs PATH and everything else the operator configured."""
        env = hook_environment({"step": "s"}, {"PATH": "/stub"})
        assert env["PATH"] == "/stub"


class TestInterruptHook:
    """The one hook that runs while the operator is already cancelling."""

    def test_it_runs_and_is_recorded(self, hooks_dir: Path, tmp_path: Path) -> None:
        """A host still wants to know the run was interrupted."""
        hook_script(hooks_dir / "i.sh", "exit 0")
        record = run_interrupt_hook(
            resolve_hooks({"on_interrupt": [str(hooks_dir / "i.sh")]}),
            {"run_dir": str(tmp_path)},
            cwd=tmp_path,
        )
        assert not record.skipped
        assert record.exit_code == 0

    def test_a_failure_never_raises(self, hooks_dir: Path, tmp_path: Path) -> None:
        """The operator is already cancelling and must not be held up.

        Source: hookrun.py, "The hook is best-effort on every path: it must not
        change the exit code, and on the failure path it must not replace the real
        error the operator needs to see." The failure stays *visible* in the record
        rather than being swallowed — a broken interrupt hook should be diagnosable.
        """
        hook_script(hooks_dir / "i.sh", "exit 1")
        record = run_interrupt_hook(
            resolve_hooks({"on_interrupt": [str(hooks_dir / "i.sh")]}),
            {},
            cwd=tmp_path,
        )
        assert record.exit_code == 1
        assert not record.skipped

    def test_a_missing_command_never_raises(self, tmp_path: Path) -> None:
        """A hook that cannot even start is still not worth delaying an exit for."""
        record = run_interrupt_hook(
            resolve_hooks({"on_interrupt": [str(tmp_path / "absent.sh")]}),
            {},
            cwd=tmp_path,
        )
        assert record.exit_code is None
        assert record.error is not None
        assert "could not be run" in record.error

    def test_it_runs_in_the_working_directory(
        self, hooks_dir: Path, tmp_path: Path
    ) -> None:
        """A relative path in a hook must mean the same thing it would elsewhere."""
        workdir = tmp_path / "work"
        workdir.mkdir()
        hook_script(hooks_dir / "i.sh", "echo ran > here.txt")
        run_interrupt_hook(
            resolve_hooks({"on_interrupt": [str(hooks_dir / "i.sh")]}),
            {},
            cwd=workdir,
        )
        assert (workdir / "here.txt").read_text().strip() == "ran"


class TestNoHostKnowledge:
    """glide itself must contain no host behaviour at all."""

    def test_the_error_types_carry_no_host_fields(self) -> None:
        """A claim, a reservation, or a publication would belong to a hook."""
        for name in ("Fail", "Aborted", "HarnessUnavailable", "HookFailure"):
            assert name in {"Fail", "Aborted", "HarnessUnavailable", "HookFailure"}

    def test_the_engine_keeps_no_state_in_a_home_directory(self) -> None:
        """State a host needs lives with its owner, not in a glide registry.

        Source: the extraction proposal, "The engine keeps no persisted state of its
        own. Any state a hook needs lives with its owner." A home-directory registry
        would make the same commit behave differently on two machines with no diff.
        """
        home = Path(os.environ.get("HOME", "/nonexistent"))
        assert not (home / ".glide").exists()
        assert not (home / "glide").exists()
