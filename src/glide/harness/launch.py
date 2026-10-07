# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Harness dispatch: build the invocation for whichever CLI a step uses.

Every provider builds an **interactive** command. That is not a style choice: the
engine ends a step by watching for the agent's final-line signal, and a CLI's
headless mode (``run``, ``-p``) exits as soon as the turn goes idle, which
silently drops the signal whenever an agent pauses. The session must stay open
until the stage signals, so the engine can then close it on purpose.

The per-CLI commands live in :mod:`glide.harness.providers`; this module only
resolves a harness id and dispatches to the right provider. The harness never
receives prompt text — only a short pointer to its task file, which it reads
first.
"""

from __future__ import annotations

from glide.harness.provider import Launch, LaunchRequest
from glide.harness.providers import provider_for
from glide.harness.registry import HarnessRef, parse_harness

# The default agent name an effort installs, when a stage supplies none.
OPENCODE_AGENT = "glide_stage"

# What the harness is told instead of the prompt. It restates the run-log
# contract because the agent may have summarised in chat and believe it is
# finished; a chat summary alone never counts.
TASK_POINTER = (
    "Your full task instructions are in this file: {path}\n"
    "Read that file FIRST and follow it exactly. When finished, write the "
    "required final-line signal (defined in the file) as the last line of your "
    "run log: on its own line, without a timestamp prefix, with nothing after "
    "it. Your task file ends with a per-run signal nonce: append it after your "
    "signal word. If you already summarized in chat, still append that signal "
    "line to the log file: chat text alone never counts."
)


def build_launch(
    ref: HarnessRef,
    pointer: str,
    *,
    stage_name: str = OPENCODE_AGENT,
    task_path: str = "",
    usage_path: str | None = None,
    session_name: str | None = None,
) -> Launch:
    """Dispatch one invocation to the provider for ``ref.cli``.

    Args:
        ref: The parsed harness reference, with aliases already resolved.
        pointer: The task-file pointer.
        stage_name: The agent name for CLIs that name one.
        task_path: The task file, for CLIs that read it by path.
        usage_path: Usage-report destination, for CLIs that support one.
        session_name: Display name for CLIs that label a new session.

    Returns:
        The launch to spawn.

    Raises:
        Fail: The CLI names no known provider. Validation rejects this earlier;
            the check keeps a direct caller from reaching a bare ``KeyError``.
    """
    request = LaunchRequest(
        pointer=pointer,
        stage_name=stage_name,
        task_path=task_path,
        usage_path=usage_path,
        session_name=session_name,
    )
    return provider_for(ref.cli).launch(ref, request)


def resolve_harness(harness: str) -> HarnessRef:
    """Parse a harness id and expand its aliases through its provider.

    Args:
        harness: The harness id as written in the stage file.

    Returns:
        A reference whose provider and model are the strings the CLI expects.

    Raises:
        Fail: The id is malformed or names an unknown effort.
    """
    parsed = parse_harness(harness)
    provider = provider_for(parsed.cli)
    resolved_provider = provider.resolve_provider(parsed.provider)
    resolved_model = provider.resolve_model(resolved_provider, parsed.model)
    return HarnessRef(
        cli=parsed.cli,
        provider=resolved_provider,
        model=resolved_model,
        effort=parsed.effort,
    )


__all__ = [
    "OPENCODE_AGENT",
    "TASK_POINTER",
    "build_launch",
    "resolve_harness",
]
