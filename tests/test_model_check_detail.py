# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The skipped model check names a live probe only for a CLI that declares one.

A CLI with no non-interactive probe cannot take a live probe, so its skipped
detail must not point at one. No real CLI runs here: a listing command fails
the test.
"""

from __future__ import annotations

import pytest

from glide.harness.launch import resolve_harness
from glide.harness.providers import provider_for


@pytest.fixture(autouse=True)
def no_cli_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail the test if a listing command would run."""

    def refuse(argv: list[str], timeout: float) -> None:
        raise AssertionError(f"a listing command ran: {argv}")

    monkeypatch.setattr("glide.harness.catalog.run_bounded", refuse)


@pytest.mark.parametrize(
    ("harness", "declares_probe"),
    [
        ("claude:m", False),
        ("cline:m", False),
        ("codex:m", True),
        ("cursor:m", True),
        ("hermes:m", True),
    ],
)
def test_a_skipped_check_names_a_live_probe_only_for_a_cli_with_one(
    harness: str, declares_probe: bool
) -> None:
    """A CLI that declares a probe is pointed at it; one without is not."""
    ref = resolve_harness(harness)
    provider = provider_for(ref.cli)
    assert (provider.probe_command(ref) is not None) == declares_probe
    ok, detail = provider.model_check(ref)
    assert ok is None
    assert "not statically verifiable" in detail
    assert ("live probe" in detail) == declares_probe
