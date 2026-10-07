# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The Codex CLI provider.

Running ``codex`` with no subcommand launches the interactive TUI; its headless
form is ``codex exec`` and is deliberately never used, because it would exit as
soon as the turn goes idle and drop the stage's signal. The TUI has no
reasoning-effort flag and no separate provider flag, so the provider and the
stage's effort ride as ``-c`` config overrides: ``provider/model`` becomes
``-c model_provider=<provider> -m <model>``, and an effort adds
``-c model_reasoning_effort=<effort>``. ``--dangerously-bypass-approvals-and-sandbox``
(alias ``--yolo``) auto-approves every permission and disables the sandbox. The
pointer is the positional prompt, so it comes last.

A ``-c`` value that does not parse as TOML is taken as a bare string, so both
``model_provider=openai`` and ``model_reasoning_effort=high`` are accepted
without quotes.
"""

from __future__ import annotations

from glide.harness.provider import HarnessProvider, HarnessRef, Launch, LaunchRequest

# Codex's binary, named once because its live probe invokes it directly.
CODEX_BINARY = "codex"


def _model_args(ref: HarnessRef) -> list[str]:
    """Return the flags naming Codex's provider, model, and reasoning effort.

    Args:
        ref: The parsed harness reference, with aliases already resolved.

    Returns:
        ``-c model_provider=...`` when a provider was named, ``-m <model>`` for a
        real model (``auto`` omits it), and ``-c model_reasoning_effort=...`` when
        an effort was given.
    """
    args: list[str] = []
    if ref.provider:
        args += ["-c", f"model_provider={ref.provider}"]
    if ref.model != "auto":
        args += ["-m", ref.model]
    if ref.effort:
        args += ["-c", f"model_reasoning_effort={ref.effort}"]
    return args


class CodexProvider(HarnessProvider):
    """Codex: interactive TUI with permissions bypassed and config overrides."""

    cli = "codex"
    binary = CODEX_BINARY

    @property
    def auto_approves_permissions(self) -> bool:
        """codex launches with the approvals-and-sandbox bypass, so no dialog."""
        return True

    def launch(self, ref: HarnessRef, request: LaunchRequest) -> Launch:
        """Build the interactive Codex command, with the pointer last."""
        cmd = [CODEX_BINARY, "--dangerously-bypass-approvals-and-sandbox"]
        return Launch(cmd=cmd + _model_args(ref) + [request.pointer])

    def probe_command(self, ref: HarnessRef) -> list[str] | None:
        """Codex's non-interactive ``exec`` form, for a live probe.

        ``--skip-git-repo-check`` lets the probe run outside a Git repository;
        the default read-only sandbox is enough for a one-word request.
        """
        cmd = [CODEX_BINARY, "exec", "--skip-git-repo-check"]
        return cmd + _model_args(ref)


__all__ = ["CODEX_BINARY", "CodexProvider"]
