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
from glide.outcomerecord import write_failed_outcome, write_outcome
from glide.plan import decide_plan, plan_harnesses, render_plan
from glide.plankeep import preserve_owner_edit, repair_staged_plan, restore_staged_plan
from glide.planprompt import prompt_plan
from glide.planstore import (
    PLAN_FILENAME,
    checked_plan,
    create_plan,
    load_driver_plan,
    load_plan,
    plan_path,
    save_plan,
)
from glide.preview import preview
from glide.recovery import REPAIR_PENDING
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
        write_failed_outcome(run, err)
        emit(config_error_payload(err))
        return EXIT_CONFIG


def _hold_saved_map(run: Run) -> None:
    """Load the saved map for ``--mark-done``, holding the last good on a bad read.

    The map is read tolerantly: an unreadable map warns once and holds the last
    good harness — the entry the driver last read, else the sidecar snapshot of
    the map the driver wrote — and never falls back to a rotation-derived
    harness, because the ledger must not record a harness nobody chose.

    Args:
        run: The run being advanced.
    """
    try:
        saved = load_plan(run.run_dir)
    except Fail as err:
        note(f"plan: {err}; holding the last good harness")
        saved = None
    if saved is not None:
        run.plan = saved
        return
    if run.plan is None:
        run.plan = load_driver_plan(run.run_dir)


def recover(run: Run, args: Any) -> int:
    """Record a finished-but-unsignalled step and advance the run.

    Args:
        run: The run to advance.
        args: The parsed command-line arguments.

    Returns:
        ``0`` when the step advanced or reached a terminal state, ``1`` otherwise.
    """
    step_id, signal = args.mark_done
    _hold_saved_map(run)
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
    fresh = bool(getattr(args, "fresh", False))
    replan = bool(getattr(args, "replan", False))
    customize = bool(getattr(args, "customize_harness", False))
    had_saved = _plan_file_exists(run)
    preserved = preserve_owner_edit(run.run_dir, fresh)
    if preserved is None and resumed is not None and not replan:
        # A plain resume after a crash between the --fresh archive and the
        # save finds no map but a staged copy: repair from the copy instead of
        # steering the operator into --replan, which would discard the edit.
        preserved = repair_staged_plan(run.run_dir)
    _check_resumed_map(run, resumed, replan)
    if preserved is not None:
        plan = _decide_preserved(run, preserved, resumed)
    else:
        plan, _changed = plan_harnesses(
            run,
            fresh=fresh or replan,
            offsets=plan_offsets(run, resumed),
            lookup=_lookup(),
        )
    if customize:
        prompt_plan(run, plan, run.display_any)
    run.plan = plan

    archive_fresh(run, fresh)
    run.run_dir.mkdir(parents=True, exist_ok=True)
    if preserved is not None and not _plan_file_exists(run):
        # The fresh-keep path restores the staged bytes here; the crash-repair
        # path has already restored them, so the map exists and this is a
        # no-op.
        restore_staged_plan(run.run_dir)
    # The driver writes the map only where the rules allow: a new map, an
    # explicit --customize-harness, or a --fresh decision. A saved map is never
    # replaced, so an owner edit survives the run untouched.
    if preserved is not None or fresh or replan or customize:
        save_plan(run.run_dir, plan)
    elif not had_saved and not create_plan(run.run_dir, plan):
        # Another process won the O_EXCL create: re-read the winner and use it
        # rather than replacing it.
        plan, _changed = plan_harnesses(
            run, offsets=plan_offsets(run, resumed), lookup=_lookup()
        )
        run.plan = plan
    if run.overlay_path is not None:
        note(f"harness overlay: {run.overlay_path}")
    note(render_plan(plan, run.run_dir / PLAN_FILENAME))
    # The stat is noted after every write above, so the first round's re-read
    # does not churn on the map this process just wrote.
    run.mark_plan_stat()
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


def _check_resumed_map(run: Run, resumed: dict[str, Any] | None, replan: bool) -> None:
    """Stop a resume whose harness map is missing, rather than re-deciding.

    Absence is a new run; but a run that is resuming had a map, and silently
    deciding a new one would switch a stage's model after part of the run
    already went. ``--replan`` is the documented way to re-decide anyway.

    Args:
        run: The run about to start.
        resumed: The resume snapshot, when the run is continuing.
        replan: Whether the operator asked to re-decide the map.

    Raises:
        Fail: The run is resuming, the map is missing, and ``--replan`` was
            not given.
    """
    if resumed is None or replan:
        return
    path = plan_path(run.run_dir)
    if path is not None and not path.is_file():
        raise Fail(
            f"plan: fix {path}: harness map is missing; add --replan to re-decide"
        )


def _plan_file_exists(run: Run) -> bool:
    """Whether a saved plan file exists, as a fast path before planning.

    The stat is only a shortcut. The guarantee is the ``O_EXCL`` create: a
    process that loses the create re-reads the winner instead of replacing it.

    Args:
        run: The run about to start.

    Returns:
        Whether the plan file exists.
    """
    path = plan_path(run.run_dir)
    return path is not None and path.is_file()


def _decide_preserved(
    run: Run, preserved: bytes, resumed: dict[str, Any] | None
) -> dict[str, Any]:
    """Re-decide a preserved owner map, filling only missing fields.

    The kept map's harness strings and present step entries stay; a missing
    ``index``, ``display``, ``offset``, ``next_count``, or ``skipped`` is
    derived, which is fill-gaps rather than never-re-decide.

    Args:
        run: The run being started over.
        preserved: The owner-edited map's bytes, staged before the archive.
        resumed: The resume snapshot, when continuing.

    Returns:
        The plan.

    Raises:
        Fail: The preserved bytes do not parse or have an unusable shape.
    """
    path = plan_path(run.run_dir)
    if path is None:
        raise Fail("plan: the run has no run directory to keep a harness map in")
    try:
        saved = checked_plan(json.loads(preserved), path)
    except ValueError as err:
        raise Fail(
            f"plan: fix {path}: the kept harness map does not parse ({err})"
        ) from err
    # The sidecar snapshot still describes the map the driver last wrote, so it
    # holds the last good harness here exactly as it does on a plain resume:
    # a typo'd owner edit warns once and is held, never re-decided.
    return decide_plan(
        run,
        saved=saved,
        offsets=plan_offsets(run, resumed),
        lookup=_lookup(),
        driver=load_driver_plan(run.run_dir),
    )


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
