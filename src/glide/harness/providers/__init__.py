# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Concrete :class:`~glide.harness.provider.HarnessProvider` implementations.

One module per CLI; this package assembles them into the registry the rest of the
engine reads. A new CLI is a new module here plus one line in :data:`PROVIDERS` —
nothing else in the engine changes.
"""

from __future__ import annotations

from glide.errors import Fail
from glide.harness.provider import HarnessProvider
from glide.harness.providers.agy import AgyProvider
from glide.harness.providers.claude import ClaudeProvider
from glide.harness.providers.cline import ClineProvider
from glide.harness.providers.cmd import CmdProvider
from glide.harness.providers.codex import CodexProvider
from glide.harness.providers.cursor import CursorProvider
from glide.harness.providers.hermes import HermesProvider
from glide.harness.providers.opencode import OpenCodeProvider

# Every CLI the engine can drive. Order is not meaningful; lookup is by cli word.
PROVIDERS: tuple[HarnessProvider, ...] = (
    AgyProvider(),
    ClaudeProvider(),
    ClineProvider(),
    CmdProvider(),
    CodexProvider(),
    CursorProvider(),
    HermesProvider(),
    OpenCodeProvider(),
)

_PROVIDER_BY_CLI: dict[str, HarnessProvider] = {p.cli: p for p in PROVIDERS}


def provider_for(cli: str) -> HarnessProvider:
    """Return the provider for a CLI word.

    Args:
        cli: The CLI word from a harness id.

    Returns:
        The provider.

    Raises:
        Fail: The CLI word names no known provider.
    """
    try:
        return _PROVIDER_BY_CLI[cli]
    except KeyError:
        raise Fail(f"unknown harness cli {cli!r}") from None


__all__ = ["PROVIDERS", "provider_for"]
