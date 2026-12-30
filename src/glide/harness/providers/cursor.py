# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The cursor provider.

The CLI word is ``cursor`` but the binary is ``agent``. The model flag is omitted
entirely for ``auto``. ``cursor`` can prompt the operator, so its permissions are
not treated as auto-approved and the idle reminder is never typed into it.
"""

from __future__ import annotations

from glide.cliparse import note
from glide.harness.provider import HarnessProvider, HarnessRef, Launch, LaunchRequest


class CursorProvider(HarnessProvider):
    """cursor: driven through the ``agent`` binary."""

    cli = "cursor"
    binary = "agent"

    def launch(self, ref: HarnessRef, request: LaunchRequest) -> Launch:
        """Build the cursor command, omitting ``--model`` for ``auto``."""
        if ref.effort:
            note(
                f"cursor: the @{ref.effort} suffix has no effect, because the "
                "cursor adapter passes no effort to the agent binary."
            )
        cmd = ["agent"]
        if ref.qualified != "auto":
            cmd += ["--model", ref.qualified]
        return Launch(cmd=cmd + [request.pointer])

    def probe_command(self, ref: HarnessRef) -> list[str] | None:
        """cursor's non-interactive ``-p`` form, for a live probe."""
        cmd = ["agent", "-p"]
        if ref.qualified != "auto":
            cmd += ["--model", ref.qualified]
        return cmd


__all__ = ["CursorProvider"]
