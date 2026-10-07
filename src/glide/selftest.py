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

import shutil
from typing import Any

from glide import cliparse
from glide.checkresult import check
from glide.harness.providers import provider_for
from glide.harness.registry import binary_for
from glide.pipeline import Pipeline
from glide.run import Run
from glide.staticcheck import check_launch_shapes


def check_binaries(run: Run) -> list[dict[str, Any]]:
    """Check that every declared harness's CLI is installed.

    Args:
        run: The run whose stages declare the harnesses.

    Returns:
        One result per distinct harness id.
    """
    results: list[dict[str, Any]] = []
    seen: set[str] = set()
    for stage in run.stages.values():
        for harness in stage.harnesses:
            if harness in seen:
                continue
            seen.add(harness)
            found = shutil.which(binary_for(harness))
            results.append(
                check(f"{harness} binary", found is not None, found or "not on PATH")
            )
    return results


def check_models(run: Run) -> list[dict[str, Any]]:
    """Check that every declared model is one the CLI can actually serve.

    Every branch is spend-free: a catalog listing where the CLI has one, and a
    local-only probe where it does not.

    Args:
        run: The run whose stages declare the harnesses.

    Returns:
        One result per distinct harness id.
    """
    results: list[dict[str, Any]] = []
    seen: set[str] = set()
    for stage in run.stages.values():
        for harness in stage.harnesses:
            if harness in seen:
                continue
            seen.add(harness)
            results.append(_model_check(harness))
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
    if not shutil.which(binary_for(harness)):
        return check(f"{harness} model listed", None, "binary not on PATH")
    ok, detail = provider_for(ref.cli).model_check(ref)
    return check(f"{harness} model listed", ok, detail)


def doctor(pipe: Pipeline) -> dict[str, Any]:
    """Report which harness CLIs a pipeline's stages need, and whether they exist.

    Args:
        pipe: The validated pipeline.

    Returns:
        One entry per distinct harness id, with the executable it needs.
    """
    seen: dict[str, dict[str, Any]] = {}
    for stage in pipe.stages.values():
        for harness in stage.harnesses:
            if harness in seen:
                continue
            binary = binary_for(harness)
            found = shutil.which(binary)
            seen[harness] = {
                "harness": harness,
                "display": stage.display_name(harness),
                "binary": binary,
                "installed": found is not None,
                "path": found,
            }
    entries = list(seen.values())
    return {
        "pipeline": str(pipe.path or ""),
        "harnesses": entries,
        "all_installed": all(item["installed"] for item in entries),
    }


def run_selftest(run: Run, live: bool = False) -> int:
    """Run the static harness checks and report.

    Args:
        run: The run whose stages declare the harnesses.
        live: Also send one-word live probes, which spend.

    Returns:
        ``0`` when no check failed. A skipped check never fails the command.
    """
    checks: list[dict[str, Any]] = []
    checks += check_launch_shapes()
    checks += check_binaries(run)
    checks += check_models(run)
    if live:
        from glide.liveprobe import probe_all

        checks += probe_all(
            [h for stage in run.stages.values() for h in stage.harnesses]
        )
    ok = all(item["ok"] for item in checks if item["ok"] is not None)
    cliparse.emit(
        {
            "selftest": "pass" if ok else "fail",
            "skipped": sum(1 for item in checks if item["ok"] is None),
            "checks": checks,
        }
    )
    return cliparse.EXIT_OK if ok else cliparse.EXIT_CONFIG


__all__ = [
    "check_binaries",
    "check_models",
    "doctor",
    "run_selftest",
]
