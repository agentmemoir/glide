# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Tests for how a hook that cannot run changes a run's outcome.

Source: `glide/hookrun.py`, `glide/runner_app.py`, `glide/runprep.py`.

A `RECORDED` point cannot change the outcome. A missing, refused, or timed-out
`post_run` or `on_blocked` hook is recorded, and the run still ends in the state
it reached. An interrupted run names the hooks that ran in its interrupted payload.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from builders import stub_invoke
from conftest import hook_script
from glide.cliparse import EXIT_INTERRUPTED
from glide.hooks import resolve_hooks
from glide.runner_app import execute
from steps import one_step
from test_authority import build_run

RUN_JSON = "run.json"


def _stub_lookup(name: str) -> str:
    """Resolve every harness to a stub path."""
    return f"/stub/{name}"


def _run(
    build: Any,
    tmp_path: Path,
    monkeypatch: Any,
    declared: dict[str, Any],
    invoke: Any,
) -> Any:
    """Build a run with the declared hooks and a stub harness.

    Args:
        build: The pipeline-builder fixture.
        tmp_path: The temp directory.
        monkeypatch: The pytest monkeypatch fixture.
        declared: The pipeline's hooks block.
        invoke: The stub harness.

    Returns:
        The run, not yet executed.
    """
    run = build_run(build, {"s": one_step()}, tmp_path)
    run.hooks = resolve_hooks(declared, tmp_path / "no-override.toml")
    plan = run.plan
    assert plan is not None

    def unchanged_plan(*_: Any, **__: Any) -> tuple[dict[str, Any], bool]:
        return plan, False

    monkeypatch.setattr("glide.runner_app._lookup", lambda: _stub_lookup)
    monkeypatch.setattr("glide.runner_app.plan_harnesses", unchanged_plan)
    monkeypatch.setattr("glide.invoke.invoke", invoke)
    return run


def _args() -> Any:
    """Return the arguments a plain live run takes."""
    from types import SimpleNamespace

    return SimpleNamespace(fresh=False, customize_harness=False, resume=False)


class TestRecordedFailureKeepsTheOutcome:
    """A recorded hook that cannot run leaves the run's outcome alone."""

    def test_a_missing_post_run_hook_still_completes_the_run(
        self, build: Any, tmp_path: Path, monkeypatch: Any
    ) -> None:
        """Source: hooks.md, post_run "recorded; never changes the outcome"."""
        absent = str(tmp_path / "absent.sh")
        run = _run(build, tmp_path, monkeypatch, {"post_run": [absent]}, stub_invoke())

        assert execute(run, _args()) == 0

        state = json.loads((run.run_dir / RUN_JSON).read_text())
        assert state["state"] == "completed"
        record = run.hook_log[-1].as_json()
        assert record["point"] == "post_run"
        assert record["error"] is not None
        assert "could not be run" in record["error"]

    def test_a_post_run_hook_past_its_deadline_still_completes_the_run(
        self,
        build: Any,
        tmp_path: Path,
        monkeypatch: Any,
        hooks_dir: Path,
    ) -> None:
        """A hung notification is recorded as a timeout, not a failed run."""
        monkeypatch.setattr("glide.hookrun.HOOK_TIMEOUT_S", 0.2)
        hook_script(hooks_dir / "slow.sh", "exec sleep 5")
        run = _run(
            build,
            tmp_path,
            monkeypatch,
            {"post_run": [str(hooks_dir / "slow.sh")]},
            stub_invoke(),
        )

        assert execute(run, _args()) == 0

        record = run.hook_log[-1].as_json()
        assert record["exit_code"] == 124
        assert "deadline" in record["error"]

    def test_a_missing_on_blocked_hook_keeps_the_blocked_outcome(
        self, build: Any, tmp_path: Path, monkeypatch: Any
    ) -> None:
        """The run stays blocked; the missing hook is only recorded."""
        absent = str(tmp_path / "absent.sh")
        run = _run(
            build,
            tmp_path,
            monkeypatch,
            {"on_blocked": [absent]},
            stub_invoke({"s": "S_BLOCKED"}),
        )

        assert execute(run, _args()) == 1

        state = json.loads((run.run_dir / RUN_JSON).read_text())
        assert state["state"] == "blocked"


class TestInterruptHookContext:
    """The interrupt hook gets the context the contract names, and is reported."""

    def test_it_receives_the_run_id_and_pipeline(
        self,
        build: Any,
        tmp_path: Path,
        monkeypatch: Any,
        hooks_dir: Path,
        capsys: Any,
    ) -> None:
        """Source: docs/hooks.md, the GLIDE_ context list."""
        seen = tmp_path / "seen.txt"
        hook_script(
            hooks_dir / "i.sh",
            f'echo "$GLIDE_RUN_ID|$GLIDE_PIPELINE|$GLIDE_HOOK_POINT" > "{seen}"',
        )

        def interrupt(*_: Any, **__: Any) -> None:
            raise KeyboardInterrupt

        run = _run(
            build,
            tmp_path,
            monkeypatch,
            {"on_interrupt": [str(hooks_dir / "i.sh")]},
            stub_invoke(),
        )
        monkeypatch.setattr("glide.runner_app.drive", interrupt)

        assert execute(run, _args()) == EXIT_INTERRUPTED
        assert seen.read_text().strip() == (
            f"{run.run_id}|{run.pipe_path or ''}|on_interrupt"
        )

    def test_the_interrupted_payload_names_the_hooks_that_ran(
        self,
        build: Any,
        tmp_path: Path,
        monkeypatch: Any,
        hooks_dir: Path,
        capsys: Any,
    ) -> None:
        """The interrupt record is not only held in memory."""
        hook_script(hooks_dir / "i.sh", "exit 0")

        def interrupt(*_: Any, **__: Any) -> None:
            raise KeyboardInterrupt

        run = _run(
            build,
            tmp_path,
            monkeypatch,
            {"on_interrupt": [str(hooks_dir / "i.sh")]},
            stub_invoke(),
        )
        monkeypatch.setattr("glide.runner_app.drive", interrupt)

        assert execute(run, _args()) == EXIT_INTERRUPTED
        payload = json.loads(capsys.readouterr().out)
        assert payload["state"] == "interrupted"
        assert payload["hooks"][-1]["point"] == "on_interrupt"
        assert payload["hooks"][-1]["exit_code"] == 0
