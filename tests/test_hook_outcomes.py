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
from glide.cliparse import EXIT_CONFIG, EXIT_INTERRUPTED
from glide.errors import Fail
from glide.hooks import resolve_hooks
from glide.runner_app import execute
from steps import edge_step, one_step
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
    steps: dict[str, Any] | None = None,
    ends: tuple[str, ...] | None = None,
) -> Any:
    """Build a run with the declared hooks and a stub harness.

    Args:
        build: The pipeline-builder fixture.
        tmp_path: The temp directory.
        monkeypatch: The pytest monkeypatch fixture.
        declared: The pipeline's hooks block.
        invoke: The stub harness.
        steps: The step definitions; one completing step when omitted.
        ends: The pipeline's end states, when it needs more than `completed`.

    Returns:
        The run, not yet executed.
    """
    kwargs: dict[str, Any] = {} if ends is None else {"ends": ends}
    run = build_run(build, steps or {"s": one_step()}, tmp_path, **kwargs)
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


class TestOnBlockedEndStates:
    """`on_blocked` runs on every terminal state that is not `completed`."""

    def test_a_rejected_run_fires_on_blocked_with_the_state(
        self,
        build: Any,
        tmp_path: Path,
        monkeypatch: Any,
        hooks_dir: Path,
    ) -> None:
        """Source: hooks.md on_blocked row; running.md exit 1 names rejected.

        Source: PHILOSOPHY.md belief 8, "Needs You. The system cannot continue
        alone." A rejected run cannot continue alone, so on_blocked fires for it.
        """
        seen = tmp_path / "seen.txt"
        hook_script(hooks_dir / "b.sh", f'echo "$GLIDE_STATE" > "{seen}"')
        run = _run(
            build,
            tmp_path,
            monkeypatch,
            {"on_blocked": [str(hooks_dir / "b.sh")]},
            stub_invoke({"s": "S_REJECTED"}),
            steps={"s": edge_step(S_REJECTED="rejected")},
            ends=("completed", "rejected"),
        )

        assert execute(run, _args()) == 1

        assert seen.read_text().strip() == "rejected"
        points = [record.as_json()["point"] for record in run.hook_log]
        assert "on_blocked" in points
        assert "post_run" in points

    def test_a_completed_run_does_not_fire_on_blocked(
        self,
        build: Any,
        tmp_path: Path,
        monkeypatch: Any,
        hooks_dir: Path,
    ) -> None:
        """Source: hooks.md, on_blocked is for a non-completed terminal state."""
        seen = tmp_path / "seen.txt"
        hook_script(hooks_dir / "b.sh", f'echo "$GLIDE_STATE" > "{seen}"')
        run = _run(
            build,
            tmp_path,
            monkeypatch,
            {"on_blocked": [str(hooks_dir / "b.sh")]},
            stub_invoke(),
        )

        assert execute(run, _args()) == 0

        assert not seen.exists()
        points = [record.as_json()["point"] for record in run.hook_log]
        assert "on_blocked" not in points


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


class TestFailureIsNotAnInterrupt:
    """A failure is not an interrupt, so on_interrupt does not run for it."""

    def test_a_failure_runs_no_interrupt_hook(
        self,
        build: Any,
        tmp_path: Path,
        monkeypatch: Any,
        hooks_dir: Path,
    ) -> None:
        """Source: docs/hooks.md, on_interrupt runs "on Ctrl-C or a signal".

        A hook that runs for a Fail is an action the run never records, so the
        operator cannot see it happened.
        """
        fired = tmp_path / "fired.txt"
        hook_script(hooks_dir / "i.sh", f'echo fired > "{fired}"')

        def refuse(*_: Any, **__: Any) -> None:
            raise Fail("harness unavailable")

        run = _run(
            build,
            tmp_path,
            monkeypatch,
            {"on_interrupt": [str(hooks_dir / "i.sh")]},
            stub_invoke(),
        )
        monkeypatch.setattr("glide.runner_app.drive", refuse)

        assert execute(run, _args()) == EXIT_CONFIG
        assert not fired.exists()


class TestHookRecordsInTheRunJson:
    """The post_run and on_blocked records a run fired are in its run.json."""

    def test_a_post_run_record_is_written_to_run_json(
        self, build: Any, tmp_path: Path, monkeypatch: Any, hooks_dir: Path
    ) -> None:
        """Source: hooks.md, "written into the run's own state: run.json and the result payload"."""
        ok = hook_script(hooks_dir / "ok.sh", "exit 0")
        run = _run(build, tmp_path, monkeypatch, {"post_run": [str(ok)]}, stub_invoke())

        assert execute(run, _args()) == 0

        state = json.loads((run.run_dir / RUN_JSON).read_text())
        assert "post_run" in [record["point"] for record in state["hooks"]]

    def test_an_on_blocked_record_is_written_to_run_json(
        self, build: Any, tmp_path: Path, monkeypatch: Any, hooks_dir: Path
    ) -> None:
        """A blocked run records its on_blocked hook in run.json."""
        ok = hook_script(hooks_dir / "ok.sh", "exit 0")
        run = _run(
            build,
            tmp_path,
            monkeypatch,
            {"on_blocked": [str(ok)]},
            stub_invoke({"s": "S_BLOCKED"}),
        )

        assert execute(run, _args()) == 1

        state = json.loads((run.run_dir / RUN_JSON).read_text())
        assert "on_blocked" in [record["point"] for record in state["hooks"]]
