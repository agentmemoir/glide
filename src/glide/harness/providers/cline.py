# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The Cline provider.

Cline's default is a one-shot act-mode run that exits when the turn goes idle, so
``-i/--tui`` is required to keep the session open until the stage signals.
``--auto-approve true`` auto-approves every tool, matching the stages' mandate.
``-P`` selects the provider and ``-m`` the model; ``--thinking`` carries the
reasoning effort. The pointer is the positional prompt, so it comes last.
"""

from __future__ import annotations

from glide.harness.provider import HarnessProvider, HarnessRef, Launch, LaunchRequest


class ClineProvider(HarnessProvider):
    """Cline: interactive TUI with tool auto-approval."""

    cli = "cline"
    binary = "cline"

    @property
    def auto_approves_permissions(self) -> bool:
        """cline launches with ``--auto-approve true``."""
        return True

    @property
    def lists_models(self) -> bool:
        """cline prints its catalog for ``cline models``."""
        return True

    def launch(self, ref: HarnessRef, request: LaunchRequest) -> Launch:
        """Build the Cline TUI command, with the pointer last."""
        cmd = ["cline", "-i", "--auto-approve", "true"]
        if ref.provider:
            cmd += ["-P", ref.provider]
        if ref.model != "auto":
            cmd += ["-m", ref.model]
        if ref.effort:
            cmd += ["--thinking", ref.effort]
        return Launch(cmd=cmd + [request.pointer])


__all__ = ["ClineProvider"]
