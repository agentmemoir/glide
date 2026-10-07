# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The Command Code (``cmd``) provider.

Never ``-p``: a headless run would exit before writing its signal. ``--trust``
skips the project trust prompt, ``--yolo`` auto-approves permissions, and the
pointer is the positional initial message so it comes last. A bad ``(model,
effort)`` pair is refused by the CLI's own spend-free probe before the session
starts, and sessions are launched with a unique ``-n`` display name so their
transcript can be found by name afterwards.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING

from glide.harness.provider import HarnessProvider, Launch, LaunchRequest
from glide.harness.usage import Usage

if TYPE_CHECKING:
    from glide.harness.registry import HarnessRef


# Command Code's binary, named once because its model-catalog probe and its live
# probe both invoke it directly.
CMD_BINARY = "cmd"


class CmdProvider(HarnessProvider):
    """Command Code: native catalog, local-only probe, JSONL transcripts."""

    cli = "cmd"
    binary = CMD_BINARY

    @property
    def auto_approves_permissions(self) -> bool:
        """cmd launches with ``--yolo``, so no dialog can appear."""
        return True

    @property
    def reads_usage(self) -> bool:
        """cmd keeps JSONL transcripts the engine can read."""
        return True

    def model_problem(self, model: str, effort: str | None) -> str | None:
        """Return the CLI's own rejection of a model/effort pair, for free."""
        from glide.harness.catalog import cmd_probe_problem

        return cmd_probe_problem(model, effort)

    def read_usage(
        self, cwd: Path, since: float, session_name: str | None = None
    ) -> Usage:
        """Read this step's cmd transcript spend."""
        from glide.harness.usage_read import read_cmd

        return read_cmd(cwd, since, session_name)

    def session_name(
        self, step_id: str, attempt: int, nonce: str | None, started: float
    ) -> str | None:
        """Return a unique display name for one cmd step attempt."""
        base = re.sub(r"[^A-Za-z0-9_-]+", "-", f"glide-{step_id}-r{attempt}")
        suffix = nonce[:8] if nonce else str(int(started))
        suffix = re.sub(r"[^A-Za-z0-9_-]+", "-", suffix).strip("-") or "x"
        return f"{base}-{suffix}"[:64]

    def probe_command(self, ref: HarnessRef) -> list[str] | None:
        """Command Code's headless ``-p`` form, for a live probe."""
        cmd = [CMD_BINARY, "-p", "--yolo", "--skip-onboarding", "--no-session"]
        if ref.qualified != "auto":
            cmd += ["-m", ref.qualified]
        if ref.effort:
            cmd += ["--effort", ref.effort]
        return cmd

    def launch(self, ref: HarnessRef, request: LaunchRequest) -> Launch:
        """Build the interactive Command Code command."""
        cmd = ["cmd", "--trust", "--yolo", "--skip-onboarding", "-m", ref.qualified]
        if ref.effort:
            cmd += ["--effort", ref.effort]
        if request.session_name:
            cmd += ["-n", request.session_name]
        return Launch(cmd=cmd + [request.pointer])


__all__ = ["CMD_BINARY", "CmdProvider"]
