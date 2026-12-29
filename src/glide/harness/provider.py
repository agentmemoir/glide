# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The contract every coding-CLI provider implements.

A *provider* is one coding-agent CLI the engine can drive: opencode, agy,
cursor, hermes, cmd, claude, cline, codex. Today the engine branches on the CLI word in
roughly eight modules, so a new CLI means an edit in each of them. This module
replaces that with one contract: the core asks a provider for what it needs, and
a new CLI is one new provider.

The contract is **capability-oriented**. Only :meth:`HarnessProvider.launch` is
mandatory; every other capability has a no-op default, so a provider overrides
exactly what its CLI supports and never has to fake the rest:

* ``auto_approves_permissions`` — no approval dialog can be waiting, so the idle
  reminder is safe to type.
* ``read_usage`` — the CLI keeps a spend record the engine can read.
* ``model_problem`` — the CLI can itself reject a bad ``(model, effort)`` pair.
* ``model_check`` / ``lists_models`` — the CLI lists its models, so a declared
  one can be validated for free.
* ``resolve_provider`` / ``resolve_model`` — the CLI has its own alias table.
* ``usage_file`` — the CLI writes its own usage report to a path.
* ``session_name`` — the CLI labels a session the engine can look up by name.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar

from glide.harness.catalog import listing_check
from glide.harness.usage import Usage


@dataclass(frozen=True, slots=True)
class HarnessRef:
    """One parsed harness identifier.

    This is the shape every provider speaks, so it lives with the provider
    contract rather than above it in the registry.

    Attributes:
        cli: The CLI word, one the engine can drive.
        provider: The provider segment, or ``None`` when absent.
        model: The model slug as the CLI takes it.
        effort: The reasoning-effort level, or ``None`` when absent.
    """

    cli: str
    provider: str | None
    model: str
    effort: str | None

    @property
    def qualified(self) -> str:
        """The model as the CLI names it: ``provider/model`` or bare ``model``."""
        return f"{self.provider}/{self.model}" if self.provider else self.model


@dataclass(frozen=True, slots=True)
class LaunchRequest:
    """Everything a provider needs to build one invocation.

    Attributes:
        pointer: The task-file pointer handed to the CLI, not the prompt text.
        stage_name: The agent name, for CLIs that name the stage.
        task_path: The task file path, for CLIs that read it by path.
        usage_path: Where a CLI that writes its own usage report should write it.
        session_name: Display name for a CLI that labels a new session.
    """

    pointer: str
    stage_name: str
    task_path: str = ""
    usage_path: str | None = None
    session_name: str | None = None


@dataclass(frozen=True, slots=True)
class Launch:
    """A ready-to-spawn command for one harness invocation.

    Attributes:
        cmd: The argument list. The task pointer is always last, because some
            adapters treat a trailing value as a prompt.
        env: The child's whole environment, or ``None`` to inherit.
        autosubmit: Press Enter repeatedly until the stage starts, for TUIs that
            pre-fill their input box but do not send it.
    """

    cmd: list[str]
    env: dict[str, str] | None = None
    autosubmit: bool = False


class HarnessProvider(ABC):
    """One coding-agent CLI, and every capability the engine can ask it for."""

    #: The CLI word before the ``:`` in a harness id.
    cli: ClassVar[str]
    #: The executable ``which`` must find for the CLI to be available.
    binary: ClassVar[str]

    @abstractmethod
    def launch(self, ref: HarnessRef, request: LaunchRequest) -> Launch:
        """Build the interactive command for one invocation of this CLI.

        Args:
            ref: The parsed harness reference, with aliases already resolved.
            request: The per-invocation inputs.

        Returns:
            The launch to spawn.
        """

    @property
    def auto_approves_permissions(self) -> bool:
        """Whether the stage runs with permissions already approved."""
        return False

    @property
    def reads_usage(self) -> bool:
        """Whether the CLI keeps a spend record the engine can read."""
        return False

    @property
    def lists_models(self) -> bool:
        """Whether ``<binary> models`` lists the catalog for a free ``model_check``."""
        return False

    def read_usage(
        self, cwd: Path, since: float, session_name: str | None = None
    ) -> Usage:
        """Read what a step spent, or an empty usage when unsupported."""
        return Usage()

    def model_problem(self, model: str, effort: str | None) -> str | None:
        """Return the CLI's own rejection of a model/effort pair, or ``None``."""
        return None

    def model_check(self, ref: HarnessRef) -> tuple[bool | None, str]:
        """Statically check one model, for free, or report it unanswerable.

        Returns ``(ok, detail)``. ``(None, detail)`` means "cannot be answered
        here", which the caller reports as skipped, never as a failure.
        """
        if not self.lists_models:
            if self.probe_command(ref) is None:
                return None, "not statically verifiable; no non-interactive probe"
            return None, "not statically verifiable; needs a live probe"
        return listing_check(self.binary, ref.qualified)

    def resolve_provider(self, provider: str | None) -> str | None:
        """Expand a provider alias, or return it unchanged."""
        return provider

    def resolve_model(self, provider: str | None, model: str) -> str:
        """Expand a model alias, or return it unchanged."""
        return model

    def usage_file(self, run_dir: Path, step_id: str, attempt: int) -> Path | None:
        """Return where the CLI writes its own usage report, or ``None``."""
        return None

    def session_name(
        self, step_id: str, attempt: int, nonce: str | None, started: float
    ) -> str | None:
        """Return the display name to label a new session with, or ``None``."""
        return None

    def probe_command(self, ref: HarnessRef) -> list[str] | None:
        """Return a non-interactive probe command (no prompt), or ``None``.

        ``None`` means the CLI has no non-interactive form worth probing, so a
        live probe is skipped rather than launched into a TUI that would hang.
        """
        return None


__all__ = [
    "HarnessProvider",
    "HarnessRef",
    "Launch",
    "LaunchRequest",
]
