# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The hermes provider.

``--usage-file`` is a *top-level* flag: it goes before the ``chat`` subcommand, or
hermes rejects the whole invocation. hermes is the one CLI that writes its own
usage report, so it is the one provider that overrides :meth:`usage_file`.
``hermes`` can prompt the operator, so its permissions are not treated as
auto-approved.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from glide.harness.provider import HarnessProvider, Launch, LaunchRequest

if TYPE_CHECKING:
    from glide.harness.registry import HarnessRef


class HermesProvider(HarnessProvider):
    """hermes: writes its own usage report; ``chat --query-file`` reads the task."""

    cli = "hermes"
    binary = "hermes"

    def usage_file(self, run_dir: Path, step_id: str, attempt: int) -> Path | None:
        """Return where hermes writes this attempt's usage report."""
        return run_dir / f"{step_id}-usage-r{attempt}.json"

    def launch(self, ref: HarnessRef, request: LaunchRequest) -> Launch:
        """Build the hermes command, with ``--usage-file`` before ``chat``."""
        cmd = ["hermes"]
        if request.usage_path:
            cmd += ["--usage-file", request.usage_path]
        cmd += ["chat", "--query-file", request.task_path]
        if ref.provider:
            cmd += ["--provider", ref.provider, "-m", ref.model]
        elif ref.model != "auto":
            cmd += ["-m", ref.model]
        if ref.effort:
            cmd += ["--reasoning", ref.effort]
        return Launch(cmd=cmd, usage_path=request.usage_path)

    def probe_command(self, ref: HarnessRef) -> list[str] | None:
        """hermes's one-shot ``-z`` form, for a live probe."""
        cmd = ["hermes", "-z"]
        if ref.provider:
            cmd += ["--provider", ref.provider, "-m", ref.model]
        return cmd


__all__ = ["HermesProvider"]
