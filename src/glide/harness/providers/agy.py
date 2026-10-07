# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The agy provider.

``agy`` is interactive and stages run with permissions already approved, so no
approval dialog can be waiting. ``-i`` takes the prompt as its *value*, so it must
come last: placed earlier it swallows the following token as prompt text, which
silently sends ``--model`` to the agent instead of the CLI.
"""

from __future__ import annotations

from glide.harness.provider import HarnessProvider, HarnessRef, Launch, LaunchRequest


class AgyProvider(HarnessProvider):
    """agy: interactive, with permissions auto-approved."""

    cli = "agy"
    binary = "agy"

    @property
    def auto_approves_permissions(self) -> bool:
        """agy launches with ``--dangerously-skip-permissions``."""
        return True

    @property
    def lists_models(self) -> bool:
        """agy prints its catalog for ``agy models``."""
        return True

    def launch(self, ref: HarnessRef, request: LaunchRequest) -> Launch:
        """Build the agy command, with ``-i`` last so it cannot eat a flag."""
        cmd = ["agy", "--dangerously-skip-permissions", "--model", ref.qualified]
        if ref.effort:
            cmd += ["--effort", ref.effort]
        return Launch(cmd=cmd + ["-i", request.pointer])

    def probe_command(self, ref: HarnessRef) -> list[str] | None:
        """agy's non-interactive ``-p`` form, for a live probe."""
        cmd = ["agy", "--model", ref.qualified, "-p"]
        if ref.effort:
            cmd += ["--effort", ref.effort]
        return cmd


__all__ = ["AgyProvider"]
