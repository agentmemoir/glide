# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The audit record that ``--repin-head`` writes describes what glide does.

Source: ``glide/headpin.py``, ``docs/ledger.md`` ("The recorded commit is
advisory evidence: a commit that moved never stops a resume").
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from glide.headpin import repin_head


def test_the_record_says_the_commit_is_advisory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The stored note claims no comparison, because no check makes one."""

    def head(_repo: Path) -> str:
        return "b" * 40

    monkeypatch.setattr("glide.headpin.git_head", head)
    ledger = tmp_path / "ledger.json"
    ledger.write_text(json.dumps({"steps": {"s": {"git_head": "a" * 40}}}))
    repin_head(SimpleNamespace(run_dir=tmp_path, repo=tmp_path), "merged baseline")
    record = json.loads(ledger.read_text())["head_repin"]
    assert (record["from"], record["to"]) == ("a" * 40, "b" * 40)
    assert "advisory" in record["note"]
    assert "compares" not in record["note"]
