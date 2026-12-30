# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""``--fresh`` starts a run over, so it is refused with a flag that continues one.

Source: ``glide/runprep.py`` (``load_resume``). Issue #315: ``--fresh`` archived the
ledger that ``--resume`` or ``--from-step`` had just been checked against.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from builders import ledger_of, stub_invoke
from conftest import stub_engine
from glide.cli import main
from glide.cliparse import EXIT_CONFIG, EXIT_OK, EXIT_TERMINAL
from steps import edge_step, one_step

CHAIN = {"a": edge_step(A_DONE="b"), "b": edge_step(B_DONE="c"), "c": one_step()}


@pytest.mark.parametrize(
    "flags", [["--from-step", "b"], ["--resume"]], ids=["from-step", "resume"]
)
def test_fresh_leaves_a_saved_run_that_it_is_asked_to_continue(
    build: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    flags: list[str],
) -> None:
    """The run stops at `c`. Without `--fresh` it goes on and keeps all records."""
    stub_engine(monkeypatch)
    monkeypatch.setattr("glide.invoke.invoke", stub_invoke({"c": "C_BLOCKED"}))
    argv = ["run", "--pipeline", str(build(CHAIN)), "--repo", str(tmp_path)]
    argv += ["--input", "run_number=1"]
    assert main(argv) == EXIT_TERMINAL
    run_dir = tmp_path / "run"
    before = {path.name: path.read_bytes() for path in run_dir.iterdir()}
    capsys.readouterr()

    assert main([*argv, "--fresh", *flags]) == EXIT_CONFIG

    assert "--fresh starts the run over" in json.loads(capsys.readouterr().out)["error"]
    assert {path.name: path.read_bytes() for path in run_dir.iterdir()} == before
    assert not list(tmp_path.glob("run.prev-*"))
    monkeypatch.setattr("glide.invoke.invoke", stub_invoke())
    assert main([*argv, *flags]) == EXIT_OK
    assert set(ledger_of(run_dir)["steps"]) == {"a", "b", "c"}
