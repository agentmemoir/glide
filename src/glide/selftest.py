# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""``glide selftest``: check a pipeline's harnesses against the live machine.

The checks here need the *live machine* — PATH, an installed CLI, its catalog —
so they cannot be hermetic and do not belong in the test suite. The hermetic
launch-shape check lives in :mod:`glide.staticcheck`; ``run_selftest`` includes it
so the operator sees a single report.

A check that cannot be answered is reported as **skipped** (``ok: null``), never as
a failure. A model-catalog command that is not installed, or a network provider
that is not configured, is an environment gap — reporting it as a failure would
train the operator to ignore red output, which is how a real failure gets missed.

``--live`` adds one-word inference probes. Those spend, so they are opt-in.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from glide import cliparse
from glide.checkresult import check
from glide.errors import Fail
from glide.examine import exists, is_file
from glide.harness.overlay import overlay_for, resolve_overlay
from glide.harness.providers import provider_for
from glide.harness.registry import binary_for, harness_lookup
from glide.pipeline import Pipeline
from glide.plan import load_plan, plan_harnesses, plan_path
from glide.run import Run
from glide.staticcheck import check_launch_shapes


def check_binaries(
    run: Run, harnesses_by_step: dict[str, list[str]] | None = None
) -> list[dict[str, Any]]:
    """Check that every declared harness's CLI is installed.

    Args:
        run: The run whose stages declare the harnesses.

    Returns:
        One result per distinct harness id.
    """
    results: list[dict[str, Any]] = []
    seen: set[str] = set()
    for step_id in run.steps:
        harnesses = (
            harnesses_by_step[step_id]
            if harnesses_by_step is not None
            else run.harnesses(step_id)
        )
        for harness in harnesses:
            if harness in seen:
                continue
            seen.add(harness)
            found = harness_lookup(binary_for(harness))
            results.append(
                check(f"{harness} binary", found is not None, found or "not on PATH")
            )
    return results


def check_models(
    run: Run, harnesses_by_step: dict[str, list[str]] | None = None
) -> list[dict[str, Any]]:
    """Check that every declared model is one the CLI can actually serve.

    Every branch is spend-free: the CLI's own catalog where it has one (with a
    local-only probe for ``cmd``), and skipped where it has none.

    Args:
        run: The run whose stages declare the harnesses.

    Returns:
        One result per distinct harness id.
    """
    from glide.harness.launch import resolve_harness

    results: list[dict[str, Any]] = []
    seen: set[str] = set()
    model_indexes: dict[tuple[str, str], list[int]] = {}
    for step_id in run.steps:
        harnesses = (
            harnesses_by_step[step_id]
            if harnesses_by_step is not None
            else run.harnesses(step_id)
        )
        for harness in harnesses:
            if harness in seen:
                continue
            seen.add(harness)
            results.append(_model_check(harness))
            ref = resolve_harness(harness)
            if provider_for(ref.cli).lists_models:
                model_indexes.setdefault((ref.cli, ref.qualified), []).append(
                    len(results) - 1
                )

    # Catalog listings check model presence, not effort variants. If any variant
    # finds the model, use that evidence for every row for the same model.
    for indexes in model_indexes.values():
        group = [results[index] for index in indexes]
        verdict = next((item for item in group if item["ok"] is True), None)
        if verdict is None:
            verdict = next((item for item in group if item["ok"] is False), group[0])
        for index in indexes:
            results[index]["ok"] = verdict["ok"]
            results[index]["detail"] = verdict["detail"]
    return results


def _model_check(harness: str) -> dict[str, Any]:
    """Check one harness's model against its CLI's catalog, for free.

    Args:
        harness: The harness id.

    Returns:
        The check result.
    """
    from glide.harness.launch import resolve_harness

    ref = resolve_harness(harness)
    if not harness_lookup(binary_for(harness)):
        return check(f"{harness} model listed", None, "binary not on PATH")
    ok, detail = provider_for(ref.cli).model_check(ref)
    return check(f"{harness} model listed", ok, detail)


def doctor(pipe: Pipeline, explicit: Path | None = None) -> dict[str, Any]:
    """Report which harness CLIs a pipeline's stages need, and whether they exist.

    Args:
        pipe: The validated pipeline.
        explicit: An overlay path that takes precedence over the sibling.

    Returns:
        One entry per distinct harness id, with the executable it needs.
    """
    seen: dict[str, dict[str, Any]] = {}
    overlay = overlay_for(pipe, explicit)
    for step_id, stage in pipe.stages.items():
        harnesses = (
            overlay.stages.get(step_id, stage.harnesses) if overlay else stage.harnesses
        )
        for harness in harnesses:
            if harness in seen:
                continue
            binary = binary_for(harness)
            found = harness_lookup(binary)
            seen[harness] = {
                "harness": harness,
                "display": (
                    overlay.names.get(harness, harness)
                    if overlay and harness not in stage.harness_names
                    else stage.display_name(harness)
                ),
                "binary": binary,
                "installed": found is not None,
                "path": found,
            }
    entries = list(seen.values())
    report: dict[str, Any] = {
        "pipeline": str(pipe.path or ""),
        "harnesses": entries,
        "all_installed": all(item["installed"] for item in entries),
    }
    if overlay is not None:
        report["harness_overlay"] = {
            "path": str(resolve_overlay(pipe.path, explicit)),
            "source": "explicit" if explicit is not None else "sibling",
        }
    return report


def unavailable_steps(pipe: Pipeline, explicit: Path | None = None) -> list[str]:
    """List the steps with no installed CLI for any harness they list.

    Args:
        pipe: The validated pipeline.
        explicit: An overlay path that takes precedence over the sibling.

    Returns:
        The step ids, in pipeline order, that cannot run on this machine.
    """
    overlay = overlay_for(pipe, explicit)
    blocked: list[str] = []
    for step_id, stage in pipe.stages.items():
        harnesses = (
            overlay.stages.get(step_id, stage.harnesses) if overlay else stage.harnesses
        )
        if not any(harness_lookup(binary_for(harness)) for harness in harnesses):
            blocked.append(step_id)
    return blocked


def run_doctor(pipe: Pipeline, explicit: Path | None = None) -> int:
    """Emit the doctor report, and fail when a step cannot run on this machine.

    Args:
        pipe: The validated pipeline.
        explicit: An overlay path that takes precedence over the sibling.

    Returns:
        ``0`` when every step has an installed harness CLI, else ``2``. The JSON
        report goes to stdout either way.
    """
    report = doctor(pipe, explicit)
    blocked = unavailable_steps(pipe, explicit)
    cliparse.emit(report)
    for step_id in blocked:
        cliparse.note(f"step {step_id}: no harness CLI is installed")
    return cliparse.EXIT_CONFIG if blocked else cliparse.EXIT_OK


def run_selftest(run: Run, live: bool = False) -> int:
    """Run the static harness checks and report.

    Args:
        run: The run whose stages declare the harnesses.
        live: Also send one-word live probes, which spend.

    Returns:
        ``0`` when no check failed. A skipped check never fails the command.
    """
    try:
        saved_harnesses = _saved_overlay_harnesses(run)
    except Fail as err:
        cliparse.emit(cliparse.config_error_payload(err))
        return cliparse.EXIT_CONFIG
    harnesses_by_step = saved_harnesses
    checks: list[dict[str, Any]] = []
    checks += check_launch_shapes()
    checks += check_binaries(run, harnesses_by_step)
    checks += check_models(run, harnesses_by_step)
    if live:
        from glide.liveprobe import probe_all

        checks += probe_all(
            [
                h
                for step_id in run.steps
                for h in (
                    harnesses_by_step[step_id]
                    if harnesses_by_step is not None
                    else run.harnesses(step_id)
                )
            ]
        )
    ok = all(item["ok"] for item in checks if item["ok"] is not None)
    report: dict[str, Any] = {
        "selftest": "pass" if ok else "fail",
        "skipped": sum(1 for item in checks if item["ok"] is None),
        "checks": checks,
    }
    if saved_harnesses is not None:
        report["harness_overlay"] = {"source": "saved plan"}
    elif run.overlay_path is not None:
        report["harness_overlay"] = {
            "path": str(run.overlay_path),
            "source": run.overlay_source,
        }
    cliparse.emit(report)
    return cliparse.EXIT_OK if ok else cliparse.EXIT_CONFIG


def _saved_overlay_harnesses(run: Run) -> dict[str, list[str]] | None:
    """Return validated saved overlay choices for a bound run, if present."""
    path = plan_path(run.run_dir)
    if path is None or not exists(path, "harness plan"):
        return None
    if not is_file(path, "harness plan"):
        raise Fail(f"harness plan: not a regular file: {path}")
    saved = load_plan(run.run_dir)
    if saved is None or saved.get("harness_overlay") is not True:
        return None
    # The same tolerant derivation the live path uses, without probing PATH:
    # a harness-only edit is reported here, never failed as a config error.
    plan, _changed = plan_harnesses(run, lookup=lambda binary: f"/saved/{binary}")
    return {
        step_id: [option["harness"] for option in plan["steps"][step_id]["options"]]
        for step_id in run.steps
    }


__all__ = [
    "check_binaries",
    "check_models",
    "doctor",
    "run_selftest",
]
