# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The application sequence: plan, gate, drive, record.

This is the order of operations for one ``glide run``, and the order is the design.

1. **Ledger maintenance**, if asked for, before anything else touches the run.
2. **The harness plan is decided before the job starts.** A plan this run
   cannot honour must stop it before the ``pre_run`` hook has claimed,
   synced, or notified anything.
3. **The plan is written to disk before the first harness starts.** The plan names
   the model for every stage; an unsaved plan must not start a job.
4. **The ``pre_run`` hook gates the run.** A host's claim, its sync, its policy
   checks all live there, and a failure stops the run at that point.
5. **Drive, then write ``result.json``, and the ``run.json`` marker after it.**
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
from glide.examine import is_file
from glide.harness.registry import harness_lookup
from glide.interruptsig import interrupt_on_signals
from glide.migration import audit, migrate
from glide.nesting import parse_json
from glide.outcomerecord import write_failed_outcome, write_outcome
from glide.plan import decide_plan, plan_harnesses, render_plan
from glide.plankeep import preserve_owner_edit, repair_staged_plan, restore_staged_plan
from glide.planprompt import prompt_plan
from glide.planstore import (
    PLAN_FILENAME,
    checked_plan,
    create_plan,
    load_driver_plan,
    plan_path,
    save_plan,
)
from glide.preview import preview
from glide.recoverapp import recover
from glide.recovery import REPAIR_PENDING
from glide.refusal import RefusedStart, refused_start
from glide.router import drive
from glide.run import Run
from glide.runlock import RunBusy, run_lock
from glide.runprep import (
    BLOCKED,
    AlreadyFinished,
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
        if getattr(args, "audit_ledger", False) and not getattr(
            args, "migrate_ledger", False
        ):
            return _ledger_report(audit(run.run_dir))
        if dry_run:
            # A preview writes nothing, so a flag that writes is refused here.
            writes = [name for name in _WRITE_FLAGS if getattr(args, name, False)]
            if writes:
                raise Fail(f"--dry-run cannot combine with {', '.join(writes)}")
            return preview(run, args)
        with run_lock(run.run_dir), interrupt_on_signals():
            return _write(run, args)
    except Aborted as err:
        emit(config_error_payload(err))
        return EXIT_CONFIG
    except KeyboardInterrupt:
        if not dry_run:
            on_interrupt(run)
        emit(interrupted_payload(run.run_dir, run.hook_records()))
        return EXIT_INTERRUPTED
    except (RunBusy, AlreadyFinished, RefusedStart) as err:
        # Another process owns the run, or it already finished: this one must not
        # touch its records.
        emit(config_error_payload(err))
        return EXIT_CONFIG
    except Fail as err:
        if not dry_run:
            write_failed_outcome(run, err, started=getattr(args, "started", False))
        emit(config_error_payload(err))
        return EXIT_CONFIG


# The flags that change the run's files before a dry run would return.
_WRITE_FLAGS = ("migrate_ledger", "repin_head", "reset_rotation")


def _write(run: Run, args: Any) -> int:
    """Run the steps that change a run's files. Called with the run lock held.

    Args:
        run: The run to change.
        args: The parsed command-line arguments.

    Returns:
        The process exit code.
    """
    if getattr(args, "migrate_ledger", False):
        return _ledger_report(migrate(run.run_dir))
    if getattr(args, "repin_head", False):
        from glide.headpin import repin_head

        emit(repin_head(run, str(getattr(args, "repin_reason", "") or "")))
        return EXIT_OK
    if getattr(args, "mark_done", None):
        return recover(run, args)
    return live(run, args)


def _ledger_report(report: Any) -> int:
    """Print a ledger audit or migration report.

    Args:
        report: The report to print.

    Returns:
        ``EXIT_OK`` when the ledger is clean, else ``EXIT_TERMINAL``.
    """
    emit(report)
    clean = not report.get("ambiguous") and not report.get("errors")
    return EXIT_OK if clean else EXIT_TERMINAL


def live(run: Run, args: Any) -> int:
    """Run a pipeline for real.

    Args:
        run: The run to execute.
        args: The parsed command-line arguments.

    Returns:
        The process exit code.

    Raises:
        Fail: The run already finished, or the driver failed.
    """
    guard_finished(run, getattr(args, "fresh", False))
    # Deciding the map before the pre_run hook stops it claiming anything. A failure
    # up to that hook is a refused start, so an earlier blocked result.json stays.
    fresh = bool(getattr(args, "fresh", False))
    replan = bool(getattr(args, "replan", False))
    customize = bool(getattr(args, "customize_harness", False))
    with refused_start():
        resumed = load_resume(run, args)
        had_saved = _plan_file_exists(run)
        preserved = preserve_owner_edit(run.run_dir, fresh)
        if preserved is None and resumed is not None and not replan:
            # A plain resume after a crash between the --fresh archive and the
            # save finds a staged copy: repair from it instead of steering the
            # operator into --replan, which would discard the edit.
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
            # Another process won the exclusive create: re-read the winner and use it
            # rather than replacing it.
            plan, _changed = plan_harnesses(
                run, offsets=plan_offsets(run, resumed), lookup=_lookup()
            )
            run.plan = plan
        if run.overlay_path is not None:
            note(f"harness overlay: {run.overlay_path}")
        note(render_plan(plan, run.run_dir / PLAN_FILENAME))
        run.mark_plan_stat()
        run.hook("pre_run", state="starting")

    from glide.invoke import invoke

    args.started = True  # from here on, a failure is the engine's, not a refusal
    outcome = drive(run, run.pipe, invoke, resumed, lookup=_lookup())
    state = str(outcome["state"])
    if state == REPAIR_PENDING:
        # A repair tick launched nothing and finished nothing, but the caller
        # needs a durable, stable outcome: write result.json, keep the resume
        # state, and leave no run.json marker so the next tick re-proves it.
        write_outcome(run, outcome)
        emit(outcome)
        return EXIT_OK
    if state != BLOCKED:
        run.hook("post_run", state=state)
    if state != "completed":
        run.hook("on_blocked", state=state)
    # The hooks above ran after drive() built the outcome, so it is refreshed here.
    outcome["hooks"] = run.hook_records()
    write_outcome(run, outcome)
    write_result(run, outcome)
    if state != BLOCKED:
        clear_resume(run)
    emit(outcome)
    return EXIT_OK if state == "completed" else EXIT_TERMINAL


def _check_resumed_map(run: Run, resumed: dict[str, Any] | None, replan: bool) -> None:
    """Stop a resume whose harness map is missing, rather than re-deciding.

    A resuming run had a map, and silently deciding a new one would switch a
    stage's model after part of the run went. ``--replan`` re-decides anyway.

    Args:
        run: The run about to start.
        resumed: The resume snapshot, when the run is continuing.
        replan: Whether the operator asked to re-decide the map.

    Raises:
        Fail: Resuming, map missing, and no ``--replan``.
    """
    if resumed is None or replan:
        return
    if (path := plan_path(run.run_dir)) and not is_file(path, "harness plan"):
        raise Fail(
            f"plan: fix {path}: harness map is missing; add --replan to re-decide"
        )


def _plan_file_exists(run: Run) -> bool:
    """Whether a saved plan file exists, as a fast path before planning.

    The guarantee is the exclusive create: a process that loses the create
    re-reads the winner instead of replacing it.

    Args:
        run: The run about to start.

    Returns:
        Whether the plan file exists.
    """
    path = plan_path(run.run_dir)
    return path is not None and is_file(path, "harness plan")


def _decide_preserved(
    run: Run, preserved: bytes, resumed: dict[str, Any] | None
) -> dict[str, Any]:
    """Re-decide a preserved owner map, filling only missing fields.

    The kept map's harness strings and step entries stay; missing fields are filled.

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
        saved = checked_plan(parse_json(preserved), path)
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
    """Return the engine's PATH lookup, after extending PATH for harness installs.

    The name stays because the suite patches it; the lookup itself lives in the
    harness registry, so there is one PATH-aware lookup, not two.

    Returns:
        The ``which`` callable.
    """
    return harness_lookup


def payload(value: Any) -> str:
    """Render a value as compact JSON, for a one-line stderr note.

    Args:
        value: The value to render.

    Returns:
        The JSON text.
    """
    return json.dumps(value)


__all__ = ["execute", "live", "payload", "preview", "recover"]
