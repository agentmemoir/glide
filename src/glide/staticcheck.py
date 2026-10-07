# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Hermetic harness checks: the launch shape of every adapter.

These checks are pure. They build each provider's launch command and inspect the
result; they never touch PATH, a CLI, or the network, so they pass or fail
identically on every machine. That is what separates them from
:mod:`glide.selftest`, which asks the live machine, and it is why a failure here
names an engine bug rather than an environment gap.

``glide selftest`` still runs them, so an operator sees one report. They live
here, rather than in :mod:`glide.selftest`, so that module keeps its promise of
holding only the checks the machine must answer.
"""

from __future__ import annotations

import json
from typing import Any

from glide.checkresult import check
from glide.harness.provider import HarnessRef, LaunchRequest
from glide.harness.providers import provider_for


def check_launch_shapes() -> list[dict[str, Any]]:
    """Check the launch command shape for every adapter.

    A wrong shape is a silent failure: the CLI starts, does something else, and
    never writes a run log, so the step hangs instead of erroring.

    Returns:
        One result per adapter.
    """
    results: list[dict[str, Any]] = []
    launch = provider_for("opencode").launch(
        HarnessRef("opencode", "provider", "some-model", "high"),
        LaunchRequest(pointer="PTR", stage_name="stage_agent"),
    )
    env = launch.env or {}
    config = json.loads(str(env["OPENCODE_CONFIG_CONTENT"]))
    results.append(
        check(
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
        check(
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
        check(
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
    cursor = provider_for("cursor").launch(
        HarnessRef("cursor", None, "m", None),
        LaunchRequest(pointer="PTR", stage_name="glide_stage"),
    )
    results.append(
        check(
            "cursor uses the agent binary with the pointer last",
            cursor.cmd == ["agent", "--model", "m", "PTR"],
            "the CLI word is cursor but the binary is agent",
        )
    )
    hermes = provider_for("hermes").launch(
        HarnessRef("hermes", None, "m", None),
        LaunchRequest(
            pointer="PTR",
            stage_name="glide_stage",
            task_path="/t.md",
            usage_path="/u.json",
        ),
    )
    results.append(
        check(
            "hermes writes its usage file before the chat subcommand",
            hermes.cmd.index("--usage-file") < hermes.cmd.index("chat"),
            "a top-level flag after chat would be rejected",
        )
    )
    claude = provider_for("claude").launch(
        HarnessRef("claude", None, "m", "high"),
        LaunchRequest(pointer="PTR", stage_name="glide_stage"),
    )
    results.append(
        check(
            "claude launches interactive with the pointer last",
            claude.cmd
            == [
                "claude",
                "--dangerously-skip-permissions",
                "--model",
                "m",
                "--effort",
                "high",
                "PTR",
            ],
            "headless -p would exit before the signal",
        )
    )
    cline = provider_for("cline").launch(
        HarnessRef("cline", None, "m", "high"),
        LaunchRequest(pointer="PTR", stage_name="glide_stage"),
    )
    results.append(
        check(
            "cline launches the TUI with tool auto-approval",
            cline.cmd
            == [
                "cline",
                "-i",
                "--auto-approve",
                "true",
                "-m",
                "m",
                "--thinking",
                "high",
                "PTR",
            ],
            "headless act-mode would exit on idle",
        )
    )
    cmdv = provider_for("cmd").launch(
        HarnessRef("cmd", None, "m", None),
        LaunchRequest(pointer="PTR", stage_name="glide_stage"),
    )
    results.append(
        check(
            "Command Code launches interactive with permissions auto-approved",
            cmdv.cmd
            == ["cmd", "--trust", "--yolo", "--skip-onboarding", "-m", "m", "PTR"],
            "no -p: a headless run would exit before writing its signal",
        )
    )
    codex = provider_for("codex").launch(
        HarnessRef("codex", "openai", "gpt-5.6", "high"),
        LaunchRequest(pointer="PTR", stage_name="glide_stage"),
    )
    results.append(
        check(
            "codex launches the TUI with the pointer last and config overrides",
            codex.cmd
            == [
                "codex",
                "--dangerously-bypass-approvals-and-sandbox",
                "-c",
                "model_provider=openai",
                "-m",
                "gpt-5.6",
                "-c",
                "model_reasoning_effort=high",
                "PTR",
            ],
            "no exec: a headless run would exit before writing its signal",
        )
    )
    return results


__all__ = ["check_launch_shapes"]
