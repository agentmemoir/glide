# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The opencode provider: the full-TUI CLI with config-injected models.

The root TUI has no ``--model`` or ``--agent`` flag, so the model and the stage's
effort are injected through ``OPENCODE_CONFIG_CONTENT``: the root ``model``
carries provider/model, and an effort adds a default primary agent whose model
selector is ``provider/model#variant``. ``--standalone`` gives the TUI its own
server so it reads that config; without it the TUI attaches to a shared
background service and ignores the injection, silently running the stage on the
wrong model. ``--auto`` auto-approves permissions. ``--prompt`` pre-fills the
input box but does not send it, so the engine presses Enter until the stage
starts.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from glide.harness.provider import HarnessProvider, HarnessRef, Launch, LaunchRequest
from glide.harness.usage import Usage

# The default agent name an effort installs when the stage supplies none.
OPENCODE_AGENT = "glide_stage"

# Short provider words and the model slugs opencode's own registry expects. No
# other CLI shares opencode's registry, so the tables are scoped to this provider.
PROVIDER_ALIASES: dict[str, str] = {
    "go": "opencode-go",
    "together": "togetherai",
}

MODEL_ALIASES: dict[tuple[str, str], str] = {
    ("togetherai", "glm-5.3-flash"): "zai-org/GLM-5.3-Flash",
    ("togetherai", "deepseek-v4.1-flash"): "deepseek-ai/DeepSeek-V4.1-Flash",
    ("openrouter", "deepseek-v4.1-flash"): "deepseek/deepseek-v4.1-flash",
}


class OpenCodeProvider(HarnessProvider):
    """opencode: full TUI, with the model and effort injected as config."""

    cli = "opencode"
    binary = "opencode"

    @property
    def auto_approves_permissions(self) -> bool:
        """opencode launches with ``--auto``, so no dialog can appear."""
        return True

    @property
    def reads_usage(self) -> bool:
        """opencode keeps session records the engine can read."""
        return True

    @property
    def lists_models(self) -> bool:
        """opencode prints its catalog for ``opencode models``."""
        return True

    def resolve_provider(self, provider: str | None) -> str | None:
        """Expand opencode's short provider aliases."""
        if provider is None:
            return None
        return PROVIDER_ALIASES.get(provider, provider)

    def resolve_model(self, provider: str | None, model: str) -> str:
        """Expand an opencode model alias, keyed by the resolved provider."""
        if provider is None:
            return model
        return MODEL_ALIASES.get((provider, model), model)

    def read_usage(
        self, cwd: Path, since: float, session_name: str | None = None
    ) -> Usage:
        """Read this step's opencode session spend."""
        from glide.harness.usage_read import read_opencode

        return read_opencode(cwd, since)

    def probe_command(self, ref: HarnessRef) -> list[str] | None:
        """opencode's headless ``run`` form, for a live probe."""
        cmd = ["opencode", "run"]
        if ref.qualified != "auto":
            cmd += ["-m", ref.qualified]
        return cmd

    def launch(self, ref: HarnessRef, request: LaunchRequest) -> Launch:
        """Build the opencode full-TUI command, or its bare default."""
        model = ref.qualified
        cmd = ["opencode", "--standalone", "--auto", "--prompt", request.pointer]
        config: dict[str, object] = {}
        if model != "auto":
            config["model"] = model
            if ref.effort:
                config["default_agent"] = request.stage_name
                config["agents"] = {
                    request.stage_name: {
                        "mode": "primary",
                        "model": f"{model}#{ref.effort}",
                    }
                }
        if not config:
            return Launch(cmd=cmd, autosubmit=True)
        return Launch(
            cmd=cmd,
            env=dict(os.environ, OPENCODE_CONFIG_CONTENT=json.dumps(config)),
            autosubmit=True,
        )


__all__ = ["OPENCODE_AGENT", "OpenCodeProvider"]
