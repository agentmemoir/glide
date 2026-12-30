# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A crash journal is replayed only when the step's own evidence proves it.

Source: ``glide/journalproof.py``. The journal is a claim: its signal, output and
target are checked against the step's newest task file and run log, and the
``post_step`` hook runs again before anything is recorded.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from builders import ledger_of, resume_of, stub_invoke
from glide.commit import read_pending
from glide.errors import HookFailure
from glide.hooks import resolve_hooks
from glide.router import drive
from steps import edge_step, one_step
from test_authority import build_run

STEPS = {"a": edge_step(A_DONE="b", A_SKIP="c"), "b": one_step(), "c": one_step()}


class Crash(RuntimeError):
    """The process ended at the simulated boundary."""


def _crashed(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, steps: dict[str, Any]
) -> Path:
    """Run the first step up to its written journal, then stop. Return the run dir."""
    from glide import routelog

    def crash(*_args: Any, **_kwargs: Any) -> None:
        """Stop before the first durable file is touched."""
        raise Crash

    run = build_run(build, steps, tmp_path)
    with monkeypatch.context() as patch:
        patch.setattr(routelog, "apply_pending", crash)
        with pytest.raises(Crash):
            drive(run, run.pipe, stub_invoke())
    assert read_pending(run.run_dir) is not None
    return Path(run.run_dir)


def _change(run_dir: Path, **fields: Any) -> None:
    """Rewrite fields of the journal."""
    path = run_dir / ".pending-commit.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), **fields}))


def _resume(
    build: Any,
    tmp_path: Path,
    steps: dict[str, Any],
    hooks: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """Resume the run. Return the outcome and the steps a harness ran for."""
    run = build_run(build, steps, tmp_path)
    if hooks is not None:
        run.hooks = resolve_hooks(hooks, tmp_path / "absent.toml")
    ran: list[str] = []
    stub = stub_invoke()

    def invoke(*args: Any, **kwargs: Any) -> Any:
        """Note the step, then answer as the stub does."""
        ran.append(str(kwargs.get("sid")))
        return stub(*args, **kwargs)

    return drive(run, run.pipe, invoke, resume_of(run.run_dir)), ran


def test_a_proven_journal_is_replayed_without_the_harness(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The step's log and task file prove the commit, so only `b` runs."""
    run_dir = _crashed(build, tmp_path, monkeypatch, STEPS)
    outcome, ran = _resume(build, tmp_path, STEPS)
    assert (outcome["state"], ran) == ("completed", ["b"])
    assert read_pending(run_dir) is None


def test_a_task_file_without_a_nonce_footer_proves_no_journal(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The log still holds the signal, but nothing says which attempt wrote it."""
    run_dir = _crashed(build, tmp_path, monkeypatch, STEPS)
    task = run_dir / "a-task-r1.md"
    task.write_text("Do the work.\n")
    resume = run_dir / "resume.json"
    saved = json.loads(resume.read_text())
    saved["task_sha256"] = hashlib.sha256(task.read_bytes()).hexdigest()
    resume.write_text(json.dumps(saved))

    _outcome, ran = _resume(build, tmp_path, STEPS)

    assert ran[0] == "a"
    assert read_pending(run_dir) is None


@pytest.mark.parametrize(
    "fields, reason",
    [
        ({"signal": "A_DONE"}, "signal is not in the step's run log"),
        ({"signal": "A_OTHER {nonce}"}, "signal is not in the step's run log"),
        ({"signal": "A_SKIP {nonce}"}, "signal is not in the step's run log"),
        ({"output": "other work"}, "output is not the step's run log"),
        ({"task_file": "a-task-r9.md"}, "newest task file"),
        ({"step": "c"}, "the run is at 'a'"),
        ({"kind": "terminal", "terminal_state": "completed"}, "routes to 'b'"),
    ],
)
def test_an_unproven_journal_records_nothing(
    build: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    fields: dict[str, str],
    reason: str,
) -> None:
    """The journal is dropped with one note, and `a` is decided from its own log."""
    run_dir = _crashed(build, tmp_path, monkeypatch, STEPS)
    nonce = str(json.loads((run_dir / ".pending-commit.json").read_text())["signal"])
    nonce = nonce.split()[-1]
    _change(run_dir, **{k: v.replace("{nonce}", nonce) for k, v in fields.items()})
    outcome, _ran = _resume(build, tmp_path, STEPS)
    assert reason in capsys.readouterr().err
    assert read_pending(run_dir) is None
    recorded = ledger_of(run_dir)["steps"]
    assert "c" not in recorded
    if "a" in recorded:
        assert recorded["a"]["signal"] == f"A_DONE {nonce}"
    assert outcome["state"] != "failed"


def test_a_journal_that_skips_ahead_is_dropped(
    build: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A resume target other than the signal's own target is not followed."""
    run_dir = _crashed(build, tmp_path, monkeypatch, STEPS)
    after = json.loads((run_dir / ".pending-commit.json").read_text())["resume_after"]
    _change(run_dir, resume_after={**after, "current": "c"})
    _resume(build, tmp_path, STEPS)
    assert "routes to 'b', not 'c'" in capsys.readouterr().err
    assert "c" not in ledger_of(run_dir)["steps"]


@pytest.mark.parametrize("steps", [STEPS, {"a": one_step()}], ids=["edge", "end"])
def test_a_refusing_hook_records_nothing_and_keeps_the_journal(
    build: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    steps: dict[str, Any],
) -> None:
    """The hook gates a replay too, and the next resume asks it again."""
    run_dir = _crashed(build, tmp_path, monkeypatch, steps)
    with pytest.raises(HookFailure):
        _resume(build, tmp_path, steps, {"post_step": ["false"]})
    assert read_pending(run_dir) is not None
    assert not (run_dir / "ledger.json").exists()
    outcome, ran = _resume(build, tmp_path, steps, {"post_step": ["true"]})
    assert outcome["state"] == "completed"
    assert "a" not in ran


def test_an_applied_journal_is_only_cleared(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A crash after the last write leaves nothing to record, so no hook runs for it."""
    from glide import routelog

    def crash(run_dir: Path) -> None:
        """Stop before the journal is cleared."""
        raise Crash(run_dir)

    steps = {"a": edge_step(A_DONE="completed")}
    run = build_run(build, steps, tmp_path)
    with monkeypatch.context() as patch:
        patch.setattr(routelog, "clear_pending", crash)
        with pytest.raises(Crash):
            drive(run, run.pipe, stub_invoke())
    outcome, ran = _resume(build, tmp_path, steps, {"post_step": ["false"]})
    assert (outcome["state"], ran) == ("completed", [])
    assert read_pending(run.run_dir) is None


def test_a_signal_seen_on_the_console_only_is_proven_from_the_capture(
    build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The console capture proves a signal that the run log does not hold."""
    from glide import routelog

    def crash(*_args: Any, **_kwargs: Any) -> None:
        """Stop before the first durable file is touched."""
        raise Crash

    def console_only(_h: str, _t: Path, log_path: Path, **kw: Any) -> Any:
        """Signal on the console and leave the run log without a signal."""
        signal = f"A_DONE {kw['nonce']}"
        capture = log_path.with_name(log_path.stem + ".tui.log")
        capture.write_text(f"work\n{signal}\n")
        log_path.write_text("work\n")
        return "work\n", {"mirror_signal": signal, "tui_log": str(capture)}

    run = build_run(build, STEPS, tmp_path)
    with monkeypatch.context() as patch:
        patch.setattr(routelog, "apply_pending", crash)
        with pytest.raises(Crash):
            drive(run, run.pipe, console_only)
    outcome, ran = _resume(build, tmp_path, STEPS)
    assert (outcome["state"], ran) == ("completed", ["b"])


def test_a_done_signal_that_names_a_blocked_end_is_dropped(
    build: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A done signal routes to `b`, so a journal that names a blocked end is not its claim."""
    run_dir = _crashed(build, tmp_path, monkeypatch, STEPS)
    path = run_dir / ".pending-commit.json"
    record = json.loads(path.read_text())
    claim = {
        **record,
        "kind": "terminal",
        "terminal_state": "blocked",
        "routed_to": "blocked",
        "resume_after": {**record["resume_after"], "current": "a"},
    }
    path.write_text(json.dumps(claim))

    outcome, _ran = _resume(build, tmp_path, STEPS)
    assert "routes to 'b', not 'blocked'" in capsys.readouterr().err
    assert read_pending(run_dir) is None
    assert outcome["state"] != "failed"
    assert ledger_of(run_dir)["steps"].get("a", {}).get("routed_to") != "blocked"


def test_one_function_decides_every_replay() -> None:
    """Recovery applies a journal only after `proven_pending` returned it."""
    source = (Path(__file__).parents[1] / "src/glide/recovery.py").read_text()
    assert source.count("proven_pending(run, ") == 3
    assert source.count(" replay(run, pending, ") == 2
