# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The dry run: validate a pipeline and print every prompt, invoking nothing.

Split from :mod:`glide.runner_app` because a preview is its own outcome with
its own output contract: operator prose on stderr, a JSON payload on stdout,
and nothing written — a previewed choice is not kept.
"""

from __future__ import annotations

from typing import Any

from glide.cliparse import EXIT_OK, emit, note
from glide.plan import plan_harnesses, render_plan
from glide.planprompt import prompt_plan
from glide.render import render_task
from glide.run import Run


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
    from glide.runner_app import _lookup  # noqa: PLC0415 - app glue, avoids the cycle

    plan, _changed = plan_harnesses(
        run,
        fresh=getattr(args, "fresh", False) or getattr(args, "replan", False),
        lookup=_lookup(),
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


__all__ = ["preview"]
