# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A ledger entry must prove the visit it is checked against.

Source: `glide/completion.py` (`already_completed`).
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from glide import completion
from glide.recovery import already_completed


def _run(attempt: dict[str, Any]) -> Any:
    """Return a run whose ledger entry for step `a` is `attempt`."""

    def prove(_step_id: str) -> dict[str, Any]:
        return attempt

    return SimpleNamespace(prove_authority=prove, outputs={"a": "out"})


@pytest.fixture(autouse=True)
def matching_output(monkeypatch: pytest.MonkeyPatch) -> None:
    """Treat the recorded output as matching, so only the visit is tested."""

    def always(_attempt: object, _text: str) -> bool:
        return True

    monkeypatch.setattr(completion, "output_matches", always)


def test_entry_for_the_current_round_proves_it() -> None:
    attempt = {"routed_to": "b", "visits": 2, "task_sha256": "h"}
    assert already_completed(_run(attempt), "a", 2, "h") == attempt


def test_entry_without_a_visit_count_does_not_prove_the_round() -> None:
    assert (
        already_completed(_run({"routed_to": "b", "task_sha256": "h"}), "a", 2, "h")
        is None
    )


@pytest.mark.parametrize("recorded", ["2", True, 2.0, None])
def test_malformed_visit_count_does_not_prove_the_round(recorded: Any) -> None:
    attempt = {"routed_to": "b", "visits": recorded, "task_sha256": "h"}
    assert already_completed(_run(attempt), "a", 2, "h") is None


@pytest.mark.parametrize("snapshot_sha", [None, "", "other"])
def test_entry_from_another_invocation_does_not_prove_the_round(
    snapshot_sha: str | None,
) -> None:
    """A commit's routing state has no task hash, and a different hash is another invocation."""
    attempt = {"routed_to": "b", "visits": 1, "task_sha256": "h"}
    assert already_completed(_run(attempt), "a", 1, snapshot_sha) is None
