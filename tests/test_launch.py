# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Tests for how each harness CLI is launched, and for the catalog parser.

A wrong launch shape is a *silent* failure: the CLI starts, does something
else, and never writes a run log, so the step hangs rather than erroring. Each
test therefore pins one adapter mistake that would fail that way.

Split from ``test_harness.py`` because the registry (which harness ids exist)
and the launch shape (how one is invoked) are separate contracts.
"""

from __future__ import annotations

import json

import pytest

from glide.errors import Fail
from glide.harness.launch import TASK_POINTER, build_launch
from glide.harness.provider import HarnessRef, Launch, LaunchRequest
from glide.harness.providers import provider_for
from glide.harness.providers.cmd import (
    CMD_LOCAL_ONLY_REFUSAL,
    CMD_PROBE_REJECTIONS,
    cmd_catalog_ids,
)


def launch_of(
    cli: str,
    model: str,
    effort: str | None = None,
    *,
    pointer: str = "PTR",
    stage_name: str = "glide_stage",
) -> Launch:
    """Build a launch through the provider, for shape assertions.

    Args:
        cli: The CLI word.
        model: ``provider/model``, a bare model, or ``auto``.
        effort: The reasoning effort, or ``None``.
        pointer: The task-file pointer.
        stage_name: The agent name for CLIs that name one.

    Returns:
        The launch.
    """
    provider, _, name = model.partition("/") if "/" in model else ("", "", model)
    ref = HarnessRef(cli, provider or None, name, effort)
    return provider_for(cli).launch(
        ref, LaunchRequest(pointer=pointer, stage_name=stage_name)
    )


class TestLaunchShapes:
    """Each adapter's argument list, and the one mistake each can make.

    A wrong shape is a *silent* failure: the CLI starts, does something else, and
    never writes a run log, so the step hangs rather than erroring.
    """

    def test_opencode_uses_the_full_tui(self) -> None:
        """Not ``opencode run``, which exits when the session goes idle."""
        cmd = launch_of("opencode", "p/m").cmd
        assert cmd == ["opencode", "--standalone", "--auto", "--prompt", "PTR"]
        assert "run" not in cmd

    def test_opencode_injects_the_model_as_config(self) -> None:
        """The v2 root TUI has no ``--model``, so config is the only channel."""
        env = launch_of("opencode", "p/m").env
        assert env is not None
        assert json.loads(env["OPENCODE_CONFIG_CONTENT"]) == {"model": "p/m"}

    def test_opencode_effort_becomes_a_primary_agent(self) -> None:
        """An effort adds a default agent whose selector carries the variant."""
        env = launch_of("opencode", "p/m", "high", stage_name="my_agent").env
        assert env is not None
        config = json.loads(env["OPENCODE_CONFIG_CONTENT"])
        assert config["default_agent"] == "my_agent"
        assert config["agents"]["my_agent"] == {
            "mode": "primary",
            "model": "p/m#high",
        }

    def test_opencode_standalone_is_always_present(self) -> None:
        """Without it the TUI attaches to a shared service and ignores the config."""
        assert "--standalone" in launch_of("opencode", "p/m").cmd

    def test_opencode_model_auto_injects_nothing(self) -> None:
        """``auto`` means the CLI's own default applies."""
        assert "OPENCODE_CONFIG_CONTENT" not in (
            launch_of("opencode", "auto").env or {}
        )

    def test_agy_prompt_flag_is_last(self) -> None:
        """``-i`` takes a *value*: anything after it becomes prompt text.

        Source: launch.py, "``-i`` takes the prompt as its *value*, so it must come
        last. Placed earlier it swallows the following token as prompt text."
        """
        cmd = launch_of("agy", "m", "high").cmd
        assert cmd[-1] == "PTR" and cmd[-2] == "-i"
        assert cmd.index("--effort") < cmd.index("-i")

    def test_agy_auto_approves_permissions(self) -> None:
        """An unattended stage cannot answer an approval dialog."""
        assert "--dangerously-skip-permissions" in launch_of("agy", "m").cmd

    def test_cursor_prompt_is_last_and_model_is_optional(self) -> None:
        """``auto`` means no ``--model`` at all."""
        assert launch_of("cursor", "auto").cmd == ["agent", "PTR"]
        assert launch_of("cursor", "m").cmd == ["agent", "--model", "m", "PTR"]

    def test_hermes_usage_file_precedes_the_subcommand(self) -> None:
        """It is a top-level flag; after ``chat`` hermes rejects the invocation."""
        cmd = (
            provider_for("hermes")
            .launch(
                HarnessRef("hermes", None, "m", None),
                LaunchRequest(
                    pointer="PTR",
                    stage_name="glide_stage",
                    task_path="/t.md",
                    usage_path="/u.json",
                ),
            )
            .cmd
        )
        assert cmd.index("--usage-file") < cmd.index("chat")

    def test_hermes_without_a_provider_omits_the_split(self) -> None:
        """A single-segment model goes to ``-m`` alone."""
        cmd = (
            provider_for("hermes")
            .launch(
                HarnessRef("hermes", None, "m", None),
                LaunchRequest(
                    pointer="PTR", stage_name="glide_stage", task_path="/t.md"
                ),
            )
            .cmd
        )
        assert "--provider" not in cmd and "-m" in cmd

    def test_command_code_launches_interactive(self) -> None:
        """Never ``-p``: a headless run would exit before writing its signal."""
        cmd = launch_of("cmd", "m", "high").cmd
        assert cmd == [
            "cmd",
            "--trust",
            "--yolo",
            "--skip-onboarding",
            "-m",
            "m",
            "--effort",
            "high",
            "PTR",
        ]
        assert "-p" not in cmd

    def test_command_code_auto_approves_permissions(self) -> None:
        """Which is also what makes the idle reminder safe here."""
        assert "--yolo" in launch_of("cmd", "m").cmd

    def test_claude_launches_interactive(self) -> None:
        """Interactive by default; ``-p/--print`` would exit before the signal."""
        cmd = launch_of("claude", "m", "high").cmd
        assert cmd == [
            "claude",
            "--dangerously-skip-permissions",
            "--model",
            "m",
            "--effort",
            "high",
            "PTR",
        ]
        assert "-p" not in cmd and "--print" not in cmd

    def test_claude_model_auto_omits_the_flag(self) -> None:
        """``auto`` means the CLI's own default applies."""
        assert launch_of("claude", "auto").cmd == [
            "claude",
            "--dangerously-skip-permissions",
            "PTR",
        ]

    def test_cline_launches_the_tui(self) -> None:
        """``-i`` keeps the session open; act-mode would exit on idle."""
        cmd = launch_of("cline", "provider/some-model", "high").cmd
        assert cmd == [
            "cline",
            "-i",
            "--auto-approve",
            "true",
            "-P",
            "provider",
            "-m",
            "some-model",
            "--thinking",
            "high",
            "PTR",
        ]

    def test_cline_without_a_provider_omits_the_split(self) -> None:
        """A bare model goes to ``-m`` alone."""
        cmd = launch_of("cline", "m").cmd
        assert "-P" not in cmd and "-m" in cmd

    def test_codex_launches_interactive_with_config_overrides(self) -> None:
        """Never ``exec``: a headless run would exit before writing its signal.

        The TUI has no effort flag and no provider flag, so the provider and the
        effort ride as ``-c`` overrides; the pointer is the positional prompt, so
        it comes last.
        """
        cmd = launch_of("codex", "openai/gpt-5.6", "high").cmd
        assert cmd == [
            "codex",
            "--dangerously-bypass-approvals-and-sandbox",
            "-c",
            "model_provider=openai",
            "-m",
            "gpt-5.6",
            "-c",
            "model_reasoning_effort=high",
            "PTR",
        ]
        assert "exec" not in cmd

    def test_codex_model_auto_bare_id_omits_model_and_provider(self) -> None:
        """``auto`` means the CLI's own default applies; no provider, no effort."""
        assert launch_of("codex", "auto").cmd == [
            "codex",
            "--dangerously-bypass-approvals-and-sandbox",
            "PTR",
        ]

    def test_codex_probe_is_headless_exec(self) -> None:
        """The live probe uses ``exec``; the TUI would wait for a keystroke."""
        ref = HarnessRef("codex", "openai", "gpt-5.6", "high")
        assert provider_for("codex").probe_command(ref) == [
            "codex",
            "exec",
            "--skip-git-repo-check",
            "-c",
            "model_provider=openai",
            "-m",
            "gpt-5.6",
            "-c",
            "model_reasoning_effort=high",
        ]

    def test_dispatch_rejects_an_unknown_cli(self) -> None:
        """Validation catches this first; the check keeps a direct caller honest."""
        with pytest.raises(Fail, match="unknown harness cli"):
            build_launch(HarnessRef("nope", None, "m", None), "PTR")

    @pytest.mark.parametrize("cli", ["cursor", "hermes"])
    def test_prompting_clis_are_excluded_from_the_reminder(self, cli: str) -> None:
        """A CLI that may wait at a dialog is never typed into.

        Source: launch.py, "A CLI that might be waiting at a confirmation dialog
        is never typed into, because the nudge could answer the dialog."
        """
        assert not provider_for(cli).auto_approves_permissions

    @pytest.mark.parametrize(
        "cli", ["opencode", "agy", "cmd", "claude", "cline", "codex"]
    )
    def test_auto_approved_clis_are_reminder_eligible(self, cli: str) -> None:
        """The reminder is only safe where permissions are already approved."""
        assert provider_for(cli).auto_approves_permissions

    def test_task_pointer_states_the_log_contract(self) -> None:
        """The pointer restates the signal rule, because chat is not the log.

        Source: launch.py, "The harness receives a short pointer to its task file"
        — and the pointer must say that a chat summary alone never counts.
        """
        assert "chat text alone never counts" in TASK_POINTER
        assert "nonce" in TASK_POINTER


class TestCommandCodeCatalog:
    """Spend-free catalog parsing, and what it must exclude."""

    LISTING = (
        "Available models  ·  2 models\n\nOpen Source\n\n"
        "deepseek/deepseek-v4-flash   fast hybrid-attention reasoning\n"
        "Moonshotai/Kimi-K3   long-horizon coding\n\n"
        'Pass the full id, or just the short name after the last "/":\n'
        "Docs:  https://example.invalid/docs\n\n"
        "Decision models (headless only)\n"
        "typesafe/jev  typed questions in, probabilities out\n"
    )

    def test_rows_are_read_and_lowercased(self) -> None:
        """The listing lowercases ids; the catalog spells some mixed-case.

        Source: providers/cmd.py, "the listing lowercases ids while the catalog itself
        spells some mixed-case; the CLI accepts either spelling, so matching is
        case-insensitive."
        """
        assert cmd_catalog_ids(self.LISTING) == {
            "deepseek/deepseek-v4-flash",
            "moonshotai/kimi-k3",
        }

    def test_headless_only_models_are_excluded(self) -> None:
        """An interactive stage naming one would be refused at launch."""
        assert "typesafe/jev" not in cmd_catalog_ids(self.LISTING)

    def test_section_headings_are_not_ids(self) -> None:
        """A heading has single-space padding, so the row pattern skips it."""
        assert "open source" not in cmd_catalog_ids(self.LISTING)

    def test_footer_text_is_not_an_id(self) -> None:
        """Neither is the trailing help block."""
        assert not any("docs" in item for item in cmd_catalog_ids(self.LISTING))

    def test_ids_containing_a_colon_are_dropped(self) -> None:
        """A colon-bearing id cannot be written as a harness id at all.

        Source: providers/cmd.py, "A catalog id containing a colon cannot be written as a
        harness id and must not be used." Offering one would produce a step that
        can never validate, because the only colon a harness id may hold is the one
        separating the cli word from the model.
        """
        assert "vendor/model:free" not in cmd_catalog_ids(
            "vendor/model:free   free tier\n"
        )

    def test_empty_listing_yields_nothing(self) -> None:
        """No output means no models, not an error."""
        assert cmd_catalog_ids("") == set()

    def test_rejection_markers_are_lowercase(self) -> None:
        """Matching is done against lowercased output, so they must be too."""
        for marker in CMD_PROBE_REJECTIONS:
            assert marker == marker.lower()

    def test_resolved_pair_is_recognised(self) -> None:
        """The local-only refusal means the pair *resolved*, which is a pass."""
        assert CMD_LOCAL_ONLY_REFUSAL == "local-only mode"
