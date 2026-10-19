# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The application sequence: plan, gate, drive, record.

This is the order of operations for one ``glide run``, and the order is the design.

1. **Ledger maintenance**, if asked for, before anything else touches the run.
2. **The harness plan is decided before the job starts.** A step with nothing
   installed, or a plan the operator declines, must stop the run *before* the
   ``pre_run`` hook has run — so nothing has been claimed, synced, or notified.
3. **The plan is written to disk before the first harness starts.** The plan names
   the model for every stage; an unsaved plan must not start a job.
4. **The ``pre_run`` hook gates the run.** A host's claim, its sync, its policy
   checks all live there, and a failure stops the run at that point.
5. **Drive, then record the terminal state and the hooks that ran.**
6. **The resume state is deleted only on a non-blocked finish.** A blocked run is
   resumable, so its resume state is the operator's way back in.
"""

from __future__ import annotations

import json
from typing import Any

from glide.cliparse import (
    EXIT_CONFIG,
    EXIT_INTERRUPTED,
    EXIT_OK,
    EXIT_TERMINAL,
    config_error_payload,
    emit,
    interrupted_payload,
    note,
)
from glide.errors import Aborted, Fail
from glide.harness.registry import default_lookup, ensure_harness_path
from glide.markdone import mark_done
from glide.migration import audit, migrate
from glide.outcomerecord import write_outcome
from glide.plan import plan_harnesses, render_plan, save_plan
from glide.planprompt import prompt_plan
from glide.recovery import REPAIR_PENDING
from glide.render import render_task
from glide.router import drive
from glide.run import Run
from glide.runprep import (
    BLOCKED,
    archive_fresh,
    clear_resume,
    guard_finished,
    load_resume,
    on_interrupt,
    plan_offsets,
    write_result,
)


def execute(run: Run, args: Any, *, dry_run: bool = False) -> int:
    """Run one pipeline to a terminal state, or preview it.

    Args:
        run: The run to execute.
        args: The parsed command-line arguments.
        dry_run: Validate and print every prompt without invoking a harness.

    Returns:
        The process exit code.
    """
    try:
        if getattr(args, "audit_ledger", False) or getattr(
            args, "migrate_ledger", False
        ):
            report = (
                migrate(run.run_dir)
                if getattr(args, "migrate_ledger", False)
                else audit(run.run_dir)
            )
            emit(report)
            clean = not report.get("ambiguous") and not report.get("errors")
            return EXIT_OK if clean else EXIT_TERMINAL
        if getattr(args, "repin_head", False):
            from glide.headpin import repin_head

            emit(repin_head(run, str(getattr(args, "repin_reason", "") or "")))
            return EXIT_OK
        if dry_run:
            return preview(run, args)
        if getattr(args, "mark_done", None):
            return recover(run, args)
        return live(run, args)
    except Aborted as err:
        emit(config_error_payload(err))
        return EXIT_CONFIG
    except KeyboardInterrupt:
        on_interrupt(run)
        emit(interrupted_payload(run.run_dir))
        return EXIT_INTERRUPTED
    except Fail as err:
        on_interrupt(run, best_effort=True)
        _write_failed_outcome(run, err)
        emit(config_error_payload(err))
        return EXIT_CONFIG


def _write_failed_outcome(run: Run, err: Fail) -> None:
    """Best-effort stable ``failed`` record when the engine itself fails.

    Args:
        run: The run that failed.
        err: The failure.
    """
    from glide.jsonio import write_json_atomic
    from glide.outcomerecord import RESULT_FILENAME, failed_record

    try:
        write_json_atomic(run.run_dir / RESULT_FILENAME, failed_record(str(err)))
    except Exception:  # noqa: BLE001 - a failure record must not mask the error
        return


def preview(run: Run, args: Any) -> int:
    """Validate a pipeline and print every rendered prompt, invoking nothing.

    A preview shows the same harness map a live run would use, and optionally
    prompts for it, but saves nothing: a previewed choice is not kept.

    The report is operator prose on stderr and the payload is JSON on stdout, so
    the output contract holds here as it does for every other command: a CI job
    that previews a pipeline parses stdout exactly as it parses a finished run.

    The payload names no run and no file, because a preview writes nothing: the
    step rows carry the plan, and the task path is reported in the prose for the
    person who is about to run the pipeline for real.

    Args:
        run: The run to preview.
        args: The parsed command-line arguments.

    Returns:
        ``0`` when the pipeline validates and every step renders.
    """
    # A preview has no completions, so prior-step context cannot come from a
    # ledger. Turning this off stops a preview demanding authority it has no way
    # to have.
    run.require_authoritative = False
    plan, _changed = plan_harnesses(
        run, fresh=getattr(args, "fresh", False), lookup=_lookup()
    )
    if getattr(args, "customize_harness", False):
        prompt_plan(run, plan, run.display_any)
    run.plan = plan
    if run.overlay_path is not None:
        note(f"harness overlay: {run.overlay_path}")
    note(render_plan(plan) + "\n  (dry run: nothing saved)")
    steps = [_preview_step(run, step_id, plan, args) for step_id in run.steps]
    note("dry-run ok: pipeline validates, all steps render")
    emit({"state": "dry_run", "steps": steps})
    return EXIT_OK


def _preview_step(
    run: Run, step_id: str, plan: dict[str, Any], args: Any
) -> dict[str, Any]:
    """Report one step's preview as prose, and return its payload row.

    Args:
        run: The run being previewed.
        step_id: The step to preview.
        plan: The run's harness plan.
        args: The parsed command-line arguments.

    Returns:
        The step's row for the preview payload. The row describes the plan; the
        rendered prompt itself is only ever displayed. ``--show-prompts`` is a
        display flag, so it must not change the payload's shape.
    """
    entry = plan["steps"][step_id]
    prompt = render_task(run, step_id, harness_name=entry["display"])
    options = [option["harness"] for option in entry["options"]]
    task_file = f"{run.run_dir}/{step_id}-task-r1.md"
    lines = [
        f"===== step {step_id} =====",
        f"harness: {options}",
        f"planned: {entry['harness']} ({entry['display']})",
    ]
    if entry["skipped"]:
        lines.append(
            "  skipped (CLI binary not on PATH): "
            + ", ".join(
                f"{item['harness']} ({item['missing_binary']})"
                for item in entry["skipped"]
            )
        )
    lines.append(f"prompt: {len(prompt.encode())} bytes -> {task_file}")
    note("\n".join(lines))
    row: dict[str, Any] = {
        "step": step_id,
        "planned": entry["harness"],
        "display": entry["display"],
        "options": options,
        "skipped": entry["skipped"],
        "prompt_bytes": len(prompt.encode()),
    }
    if getattr(args, "show_prompts", False):
        note(prompt)
    return row


def recover(run: Run, args: Any) -> int:
    """Record a finished-but-unsignalled step and advance the run.

    Args:
        run: The run to advance.
        args: The parsed command-line arguments.

    Returns:
        ``0`` when the step advanced or reached a terminal state, ``1`` otherwise.
    """
    step_id, signal = args.mark_done
    outcome = mark_done(run, step_id, signal, force=getattr(args, "force", False))
    write_result(run, outcome)
    if outcome["state"] != BLOCKED:
        clear_resume(run)
    emit(outcome)
    state = str(outcome["state"])
    advanced = state == "advanced" or state in run.pipe.ends
    return EXIT_OK if advanced else EXIT_TERMINAL


def live(run: Run, args: Any) -> int:
    """Run a pipeline for real.

    Args:
        run: The run to execute.
        args: The parsed command-line arguments.

    Returns:
        The process exit code.

    Raises:
        Fail: The run already finished, a resume target is unproven, or the
            driver itself failed.
    """
    guard_finished(run, getattr(args, "fresh", False))
    resumed = load_resume(run, args)
    # Deciding the map before the pre_run hook is deliberate: a plan this run
    # cannot honour must stop it having claimed anything.
    plan, changed = plan_harnesses(
        run,
        fresh=getattr(args, "fresh", False),
        offsets=plan_offsets(run, resumed),
        lookup=_lookup(),
    )
    if getattr(args, "customize_harness", False):
        prompt_plan(run, plan, run.display_any)
    run.plan = plan

    archive_fresh(run, getattr(args, "fresh", False))
    run.run_dir.mkdir(parents=True, exist_ok=True)
    if changed:
        save_plan(run.run_dir, plan)
    if run.overlay_path is not None:
        note(f"harness overlay: {run.overlay_path}")
    note(render_plan(plan, run.run_dir / "harnesses.json"))
    run.hook("pre_run", state="starting")

    from glide.invoke import invoke

    outcome = drive(run, run.pipe, invoke, resumed)
    state = str(outcome["state"])
    if state == REPAIR_PENDING:
        # A repair tick launched nothing and finished nothing, but the caller
        # needs a durable, stable outcome: write result.json and keep the resume
        # state. No run.json terminal marker is written, so the run stays open
        # and the next tick re-proves the repair and advances.
        write_outcome(run, outcome)
        emit(outcome)
        return EXIT_OK
    run.hook("post_run" if state != BLOCKED else "on_blocked", state=state)
    write_result(run, outcome)
    write_outcome(run, outcome)
    if state != BLOCKED:
        clear_resume(run)
    emit(outcome)
    return EXIT_OK if state == "completed" else EXIT_TERMINAL


def _lookup() -> Any:
    """Return the real PATH lookup, after extending PATH for harness installs.

    The availability check and the invocation must see the same PATH, or a skip
    could be decided against a PATH the harness would not have run under.

    Returns:
        The ``which`` callable.
    """
    ensure_harness_path()
    return default_lookup


def payload(value: Any) -> str:
    """Render a value as compact JSON, for a one-line stderr note.

    Args:
        value: The value to render.

    Returns:
        The JSON text.
    """
    return json.dumps(value)


__all__ = ["execute", "live", "payload", "preview", "recover"]
