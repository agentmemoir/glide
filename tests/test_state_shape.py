# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A malformed state file is a config error with a JSON payload, not a traceback.

Source: ``glide/runprep.py``, ``glide/jsonio.py``, ``glide/ledger.py``. Each
case below used to escape the command as a raw exception with empty stdout.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from builders import stub_invoke
from glide.cli import main
from glide.cliparse import EXIT_CONFIG
from steps import one_step


@pytest.mark.parametrize(
    "files",
    [
        {"resume.json": b"{}"},
        {"resume.json": b'{"current": 3}'},
        {"resume.json": b'{"current": "s", "outputs": []}'},
        {"run.json": b"[]"},
        {"resume.json": b'{"current": "s"}', "ledger.json": b"\xff\xfe"},
    ],
    ids=[
        "resume-empty",
        "resume-bad-current",
        "resume-bad-outputs",
        "run-json-list",
        "ledger-not-utf8",
    ],
)
def test_malformed_state_is_a_config_error(
    build: Any,
    tmp_path: Path,
    files: dict[str, bytes],
    monkeypatch: pytest.MonkeyPatch,
    capsys: Any,
) -> None:
    """Each malformed state file stops the run with a config_error payload."""
    monkeypatch.setattr("glide.invoke.invoke", stub_invoke({"s": "S_DONE"}))
    pipe = build({"s": one_step()}, inputs={"run_number": 1})
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    for name, body in files.items():
        (run_dir / name).write_bytes(body)
    code = main(["run", "--pipeline", str(pipe), "--repo", str(tmp_path), "--resume"])
    assert code == EXIT_CONFIG
    assert json.loads(capsys.readouterr().out)["state"] == "config_error"
