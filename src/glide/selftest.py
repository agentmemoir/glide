# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""``glide selftest``: static harness checks against a pipeline's stages.

These are the checks that need the *live machine*, so they cannot be hermetic and
do not belong in the test suite. Everything that can be tested without a real CLI
is in ``tests/`` instead; this command is the part that has to ask the actual
environment.

A check that cannot be answered is reported as **skipped** (``ok: null``), never as
a failure. A model-catalog command that is not installed, or a network provider
that is not configured, is an environment gap — reporting it as a failure would
train the operator to ignore red output, which is how a real failure gets missed.

``--live`` adds one-word inference probes. Those spend, so they are opt-in.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from typing import Any

from glide import cliparse
from glide.harness.catalog import cmd_catalog_check
from glide.harness.providers.cmd import CMD_BINARY
from glide.harness.registry import binary_for
from glide.pipeline import Pipeline
from glide.run import Run

# A catalog probe is bounded so a hung CLI cannot hold the check open.
CATALOG_TIMEOUT_S = 120

# The live probe waits for one word, so it gets a generous budget. It spends.
LIVE_PROBE_TIMEOUT_S = 300


def _check(name: str, ok: bool | None, detail: str = "") -> dict[str, Any]:
    """Build one check result.

    Args:
        name: What was checked.
        ok: ``True``, ``False``, or ``None`` for "could not be answered here".
        detail: Human-readable evidence.

    Returns:
        The result.
    """
    return {"check": name, "ok": None if ok is None else bool(ok), "detail": detail}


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
                _check(f"{harness} binary", found is not None, found or "not on PATH")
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
        return _check(f"{harness} model listed", None, "binary not on PATH")
    if ref.cli == "cmd":
        ok, detail = cmd_catalog_check(ref.qualified, ref.effort)
        return _check(f"{harness} model listed", ok, detail)
    if ref.cli in ("cursor", "hermes"):
        return _check(
            f"{harness} model listed",
            None,
            "not statically verifiable; needs a live probe",
        )
    ok, detail = _catalog_listing(ref.cli, ref.qualified)
    return _check(f"{harness} model listed", ok, detail)


def _catalog_listing(cli: str, model: str) -> tuple[bool | None, str]:
    """Check a model against a CLI's catalog listing.

    Args:
        cli: The CLI word.
        model: The qualified model to look for.

    Returns:
        ``(ok, detail)``, with ``None`` when the catalog is unavailable.
    """
    listing = [CMD_BINARY, "--list-models"] if cli == "cmd" else [cli, "models"]
    try:
        result = subprocess.run(
            listing,
            capture_output=True,
            text=True,
            timeout=CATALOG_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None, f"{cli} model catalog unavailable"
    if result.returncode != 0:
        return None, f"{cli} model catalog unavailable"
    needle = model.rsplit("/", 1)[-1]
    found = needle.lower() in result.stdout.lower()
    return found, f"slug in {cli} models" if found else f"{needle} missing"


def check_launch_shapes() -> list[dict[str, Any]]:
    """Check the launch command shape for every adapter.

    A wrong shape is a silent failure: the CLI starts, does something else, and
    never writes a run log, so the step hangs instead of erroring.

    Returns:
        One result per adapter.
    """
    results: list[dict[str, Any]] = []
    from glide.harness.provider import LaunchRequest
    from glide.harness.providers import provider_for
    from glide.harness.registry import HarnessRef

    launch = provider_for("opencode").launch(
        HarnessRef("opencode", "provider", "some-model", "high"),
        LaunchRequest(pointer="PTR", stage_name="stage_agent"),
    )
    env = launch.env or {}
    config = json.loads(str(env["OPENCODE_CONFIG_CONTENT"]))
    results.append(
        _check(
            "opencode launch carries model and effort as config",
            launch.cmd == ["opencode", "--standalone", "--auto", "--prompt", "PTR"]
            and config["model"] == "provider/some-model"
            and config["default_agent"] == "stage_agent"
            and config["agents"]["stage_agent"]
            == {"mode": "primary", "model": "provider/some-model#high"},
            "no --model flag exists on the root TUI, so config is the only channel",
        )
    )
    bare = provider_for("opencode").launch(
        HarnessRef("opencode", None, "auto", "high"),
        LaunchRequest(pointer="PTR", stage_name="glide_stage"),
    )
    bare_env = bare.env or {}
    results.append(
        _check(
            "opencode launch with model=auto injects no config",
            bare.cmd == ["opencode", "--standalone", "--auto", "--prompt", "PTR"]
            and "OPENCODE_CONFIG_CONTENT" not in bare_env,
            "the CLI's own default applies",
        )
    )
    agy = provider_for("agy").launch(
        HarnessRef("agy", None, "m", "high"),
        LaunchRequest(pointer="PTR", stage_name="glide_stage"),
    )
    results.append(
        _check(
            "agy prompt flag is last so it cannot swallow --effort",
            agy.cmd
            == [
                "agy",
                "--dangerously-skip-permissions",
                "--model",
                "m",
                "--effort",
                "high",
                "-i",
                "PTR",
            ],
            "-i takes a value; anything after it becomes prompt text",
        )
    )
    cmdv = provider_for("cmd").launch(
        HarnessRef("cmd", None, "m", None),
        LaunchRequest(pointer="PTR", stage_name="glide_stage"),
    )
    results.append(
        _check(
            "Command Code launches interactive with permissions auto-approved",
            cmdv.cmd
            == [CMD_BINARY, "--trust", "--yolo", "--skip-onboarding", "-m", "m", "PTR"],
            "no -p: a headless run would exit before writing its signal",
        )
    )
    return results


def check_harness_tokens(run: Run) -> list[dict[str, Any]]:
    """Check that every declared harness id has a display name.

    An unmapped id would put a raw model slug in front of a human in every rendered
    prompt, so this is a formatting contract worth failing on.

    Args:
        run: The run whose stages declare the harnesses.

    Returns:
        One result.
    """
    unmapped = sorted(
        {
            harness
            for stage in run.stages.values()
            for harness in stage.harnesses
            if harness not in stage.harness_names
        }
    )
    return [
        _check(
            "every declared harness has a display name",
            not unmapped,
            "all mapped" if not unmapped else f"unmapped: {unmapped}",
        )
    ]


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
    checks += check_harness_tokens(run)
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
    "CATALOG_TIMEOUT_S",
    "LIVE_PROBE_TIMEOUT_S",
    "check_binaries",
    "check_harness_tokens",
    "check_launch_shapes",
    "check_models",
    "doctor",
    "run_selftest",
]
