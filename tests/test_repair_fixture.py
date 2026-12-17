# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A hermetic two-tick repair: developer -> adversary, no host state.

Builds a synthetic run directory in ``tmp_path`` with a nonce-matched run log,
a task snapshot, an empty-output resume snapshot, and no ledger. Tick one repairs
from the evidence and pauses; tick two proves the entry and advances. No host
run directory, network, or large log is read, and the stub harness fails the test
if the repaired step is invoked again.

Source: ``glide/repair.py``, ``glide/recovery.py``, ``glide/outcomerecord.py``.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from glide.authority import load_ledger
from glide.jsonio import sha_file, sha_str
from glide.outcomerecord import RESULT_FILENAME
from glide.plan import save_plan
from glide.runner_app import execute
from steps import one_step
from test_authority import build_run

NONCE = "465fa318"
LOG_TEXT = f"dev work\nDEVELOPER_DONE {NONCE}\n"
TASK_FILE = (
    "Do the work.\n\n"
    f"## Signal nonce for this invocation: `{NONCE}`\n\n"
    "Append this nonce as a separate token after your signal word.\n"
)


def _lookup(name: str) -> str:
    """Resolve every harness to a stub path."""
    return f"/stub/{name}"


def _args() -> SimpleNamespace:
    """Return the CLI arguments a resume tick reads."""
    return SimpleNamespace(fresh=False, customize_harness=False, resume=True)


def _synthetic_run(build: Any, tmp_path: Path, monkeypatch: Any) -> Any:
    """Build the synthetic run directory and its stub harness.

    Args:
        build: The pipeline-builder fixture.
        tmp_path: The temp directory.
        monkeypatch: The pytest monkeypatch fixture.

    Returns:
        The run, and the list of invoked step ids.
    """
    steps = {
        "developer": {
            "record_as": "S",
            "bindings": {"X": "work"},
            "when": {"DEVELOPER_DONE": "adversary"},
        },
        "adversary": one_step(),
    }
    run = build_run(build, steps, tmp_path)
    plan = run.plan
    assert plan is not None
    (run.run_dir / "developer-task-r1.md").write_text(TASK_FILE)
    (run.run_dir / "developer-task-r1.log").write_text(LOG_TEXT)
    (run.run_dir / "resume.json").write_text(
        json.dumps(
            {
                "current": "developer",
                "outputs": {},
                "visits": {"developer": 1},
                "harness_use": {"developer": 0},
                "prev_step": None,
                "transcript": [],
                "events": [],
                "task_file": "developer-task-r1.md",
                "task_sha256": sha_file(run.run_dir / "developer-task-r1.md"),
            }
        )
    )
    save_plan(run.run_dir, plan)
    invoked: list[str] = []

    def invoke(
        harness: str,
        task_path: Path,
        log_path: Path,
        *,
        sid: str | None = None,
        nonce: str | None = None,
        **_: Any,
    ) -> tuple[str, dict[str, Any]]:
        step = str(sid)
        invoked.append(step)
        if step == "developer":
            raise AssertionError("the repaired step must not be invoked again")
        log_path.write_text(f"adv work\nADVERSARY_DONE {nonce}\n")
        return log_path.read_text(), {}

    def unchanged_plan(*_: Any, **__: Any) -> tuple[dict[str, Any], bool]:
        return plan, False

    monkeypatch.setattr("glide.runner_app._lookup", lambda: _lookup)
    monkeypatch.setattr("glide.runner_app.plan_harnesses", unchanged_plan)
    monkeypatch.setattr("glide.invoke.invoke", invoke)
    return run, invoked


def test_two_tick_repair_end_to_end(
    build: Any, tmp_path: Path, monkeypatch: Any
) -> None:
    """Tick one repairs and pauses; tick two proves and advances, no re-run."""
    run, invoked = _synthetic_run(build, tmp_path, monkeypatch)

    assert execute(run, _args()) == 0
    paused = json.loads((run.run_dir / RESULT_FILENAME).read_text())
    assert paused["state"] == "repair_pending"
    assert paused["step"] == "developer"
    assert paused["via"] == "auto-repair"
    assert not (run.run_dir / "run.json").exists()
    assert not (run.run_dir / "repair.json").exists()
    assert (run.run_dir / "resume.json").is_file()
    assert invoked == []

    resumed = json.loads((run.run_dir / "resume.json").read_text())
    assert resumed["current"] == "developer"
    assert resumed["outputs"]["developer"] == LOG_TEXT
    assert resumed["visits"]["developer"] == 1

    ledger = load_ledger(run.run_dir)
    assert ledger is not None
    entry = ledger["steps"]["developer"]
    assert entry["via"] == "auto-repair"
    assert entry["repaired_at"]
    assert entry["output_sha256"] == sha_str(LOG_TEXT)

    assert execute(run, _args()) == 0
    done = json.loads((run.run_dir / RESULT_FILENAME).read_text())
    assert done["state"] == "done"
    assert done["step"] == "adversary"
    assert invoked == ["adversary"]
    assert run.visits["developer"] == 1
    assert run.outputs["developer"] == LOG_TEXT
    assert sha_str(run.outputs["developer"]) == entry["output_sha256"]
