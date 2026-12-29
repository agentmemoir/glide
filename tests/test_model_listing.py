# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The free model check runs ``<binary> models`` only where that lists models.

A CLI with no ``models`` subcommand reads the word as a prompt, so the check must
not run it. No real CLI runs here: the listing command is stubbed.
"""

from __future__ import annotations

import subprocess

import pytest

from glide.harness.launch import resolve_harness
from glide.harness.providers import provider_for


@pytest.fixture
def ran(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """Record every listing command, and answer it with a list naming ``m``."""
    commands: list[list[str]] = []

    def record(argv: list[str], timeout: float) -> subprocess.CompletedProcess[bytes]:
        commands.append(argv)
        return subprocess.CompletedProcess(argv, 0, b"m\n", b"")

    monkeypatch.setattr("glide.harness.catalog.run_bounded", record)
    return commands


@pytest.mark.parametrize("harness", ["claude:m", "cline:m"])
def test_a_cli_with_no_models_subcommand_is_skipped_unrun(
    harness: str, ran: list[list[str]]
) -> None:
    """The check reports skipped and starts nothing."""
    ref = resolve_harness(harness)
    ok, _detail = provider_for(ref.cli).model_check(ref)
    assert (ok, ran) == (None, [])


@pytest.mark.parametrize("cli", ["agy", "opencode"])
def test_a_cli_with_a_models_subcommand_is_checked(
    cli: str, ran: list[list[str]]
) -> None:
    """The listing runs and answers for the model."""
    ref = resolve_harness(f"{cli}:m")
    ok, _detail = provider_for(ref.cli).model_check(ref)
    assert (ok, ran) == (True, [[cli, "models"]])
