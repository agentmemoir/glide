# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The Claude Code provider.

``claude`` starts an interactive session by default; its headless mode,
``-p/--print``, is deliberately never used, because it would exit before the
stage writes its signal. ``--model`` names the session's model and ``--effort``
its reasoning effort, so both ride as flags rather than config.
``--dangerously-skip-permissions`` auto-approves every permission, which the
stages mandate. The pointer is the positional prompt, so it comes last.
"""

from __future__ import annotations

from glide.harness.provider import HarnessProvider, HarnessRef, Launch, LaunchRequest


class ClaudeProvider(HarnessProvider):
    """Claude Code: interactive by default, permissions auto-approved."""

    cli = "claude"
    binary = "claude"

    @property
    def auto_approves_permissions(self) -> bool:
        """claude launches with ``--dangerously-skip-permissions``."""
        return True

    @property
    def lists_models(self) -> bool:
        """claude prints its catalog for ``claude models``."""
        return True

    def launch(self, ref: HarnessRef, request: LaunchRequest) -> Launch:
        """Build the Claude Code command, with the pointer last."""
        cmd = ["claude", "--dangerously-skip-permissions"]
        if ref.qualified != "auto":
            cmd += ["--model", ref.qualified]
        if ref.effort:
            cmd += ["--effort", ref.effort]
        if request.session_name:
            cmd += ["-n", request.session_name]
        return Launch(cmd=cmd + [request.pointer])


__all__ = ["ClaudeProvider"]
