# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""JSON nested past the parser's depth is refused like any other bad JSON.

Source: ``glide/jsonio.py``, ``glide/nesting.py``, ``glide/runprep.py``,
``glide/runner_app.py``, ``glide/rotation.py``, ``glide/jsonc.py``,
``glide/ledger.py``, ``glide/signals.py``. The standard parser raises ``RecursionError`` for such text, which is not a ``ValueError``,
so each reader below used to end the command with a traceback. Text the parser
accepts can still be nested too deeply to serialise; one bound covers both ways.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from builders import HARNESS_A, resume_of, stub_invoke
from conftest import stub_engine
from glide.cli import main
from glide.cliparse import EXIT_CONFIG, EXIT_OK
from glide.commit import read_pending
from glide.errors import Fail
from glide.harness.usage_cmd import cmd_project_slug, read_cmd
from glide.harness.usage_read import opencode_sessions
from glide.jsonc import read_jsonc
from glide.jsonio import read_json, write_json_atomic
from glide.ledger import artifact_is_empty
from glide.repairmarker import read_marker
from glide.rotation import load_rotation, rotation_file
from glide.signals import find_signal
from steps import one_step

DEEP = "[" * 100_000
RESUMABLE = '{"current": "s"}'
PLAN = json.dumps({"version": 1, "steps": {"s": {"harness": HARNESS_A}}})


def nested(depth: int) -> str:
    """Return closed lists nested this deep, so the parser may accept them."""
    return "[" * depth + "]" * depth


@pytest.mark.parametrize(
    "files",
    [
        {"resume.json": DEEP},
        {"run.json": DEEP},
        {"resume.json": RESUMABLE, "ledger.json": DEEP},
        {"resume.json": RESUMABLE, "harnesses.json": DEEP},
        {"resume.json": RESUMABLE, ".pending-commit.json": DEEP},
    ],
    ids=["resume", "run", "ledger", "harnesses", "pending-commit"],
)
def test_a_deep_state_file_is_a_config_error(
    build: Any,
    tmp_path: Path,
    files: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: Any,
) -> None:
    """The run stops with a config_error payload, not a traceback."""
    monkeypatch.setattr("glide.invoke.invoke", stub_invoke({"s": "S_DONE"}))
    pipe = build({"s": one_step()}, inputs={"run_number": 1})
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    for name, body in files.items():
        (run_dir / name).write_text(body)
    code = main(["run", "--pipeline", str(pipe), "--repo", str(tmp_path), "--resume"])
    assert code == EXIT_CONFIG
    assert json.loads(capsys.readouterr().out)["state"] == "config_error"


# Every supported parser and serialiser accepts 300 levels; 1500 levels parse on
# Python 3.12 and later.
@pytest.mark.parametrize("depth", [300, 1500])
@pytest.mark.parametrize(
    ("name", "body"),
    [
        ("resume.json", '{"current": "s", "events": [{"x": %s}]}'),
        ("ledger.json", '{"steps": {}, "order": [], "x": %s}'),
        ("harnesses.json", PLAN[:-1] + ', "x": %s}'),
    ],
)
def test_a_nested_extra_value_in_a_state_file_is_a_config_error(
    build: Any,
    tmp_path: Path,
    name: str,
    body: str,
    depth: int,
    monkeypatch: pytest.MonkeyPatch,
    capsys: Any,
) -> None:
    """A value that parses but is nested too deeply names its file and stops."""
    stub_engine(monkeypatch)
    pipe = build({"s": one_step()}, inputs={"run_number": 1})
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "resume.json").write_text(RESUMABLE)
    (run_dir / "harnesses.json").write_text(PLAN)
    (run_dir / name).write_text(body.replace("%s", nested(depth)))
    code = main(["run", "--pipeline", str(pipe), "--repo", str(tmp_path), "--resume"])
    assert code == EXIT_CONFIG
    error = json.loads(capsys.readouterr().out)["error"]
    assert f"{name} does not parse" in error


@pytest.mark.parametrize("depth", [300, 1500, 90_000])
def test_a_nested_state_in_the_finished_record_is_unparseable(
    build: Any, tmp_path: Path, depth: int, capsys: Any
) -> None:
    """The refusal to rerun does not repeat a value nested past the bound."""
    pipe = build({"s": one_step()}, inputs={"run_number": 1})
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "run.json").write_text(f'{{"state": {nested(depth)}}}')
    code = main(["run", "--pipeline", str(pipe), "--repo", str(tmp_path)])
    assert code == EXIT_CONFIG
    error = json.loads(capsys.readouterr().out)["error"]
    assert error.startswith("run already finished as unparseable;")


@pytest.mark.parametrize("depth", [300, 1500])
def test_a_nested_kept_harness_map_is_a_config_error(
    build: Any,
    tmp_path: Path,
    depth: int,
    monkeypatch: pytest.MonkeyPatch,
    capsys: Any,
) -> None:
    """A fresh run refuses the edited map it would keep, and starts no harness."""
    seen = stub_engine(monkeypatch)
    pipe = build({"s": one_step()}, inputs={"run_number": 1})
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "run.json").write_text('{"state": "completed"}')
    (run_dir / "harnesses.json").write_text(PLAN[:-1] + f', "x": {nested(depth)}}}')
    code = main(["run", "--pipeline", str(pipe), "--repo", str(tmp_path), "--fresh"])
    assert code == EXIT_CONFIG
    error = json.loads(capsys.readouterr().out)["error"]
    assert "the kept harness map does not parse" in error
    assert seen == []


@pytest.mark.parametrize("crash", [False, True], ids=["resume", "replay"])
def test_a_resume_file_at_the_bound_completes_through_the_journal(
    build: Any, tmp_path: Path, crash: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What resume.json may hold is journalled, and replayed after a crash."""
    seen = stub_engine(monkeypatch)
    pipe = build({"s": one_step()}, inputs={"run_number": 1})
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    # The snapshot, its event list and the event are the first three levels.
    event = json.loads(f'{{"x": {nested(197)}}}')
    resume = run_dir / "resume.json"
    write_json_atomic(resume, {"current": "s", "events": [event]})
    with pytest.raises(Fail, match="nested deeper than 200 levels"):
        write_json_atomic(resume, {"current": "s", "events": [{"x": [event["x"]]}]})
    (run_dir / "harnesses.json").write_text(PLAN)
    argv = ["run", "--pipeline", str(pipe), "--repo", str(tmp_path), "--resume"]
    if crash:

        def stop(*_args: Any, **_kwargs: Any) -> None:
            raise RuntimeError("crash after the journal")

        with monkeypatch.context() as patch:
            patch.setattr("glide.routelog.apply_pending", stop)
            with pytest.raises(RuntimeError, match="crash after the journal"):
                main(argv)
        assert read_pending(run_dir) is not None
        assert resume_of(run_dir)["events"] == [event]
    assert main(argv) == EXIT_OK
    assert len(seen) == 1
    assert read_pending(run_dir) is None
    assert json.loads((run_dir / "run.json").read_text())["events"][0] == event


@pytest.mark.parametrize("kind", ["list", "tuple", "dict"])
def test_a_deep_value_is_not_written(tmp_path: Path, kind: str) -> None:
    """A deep value fails like an unserialisable one and changes no file."""
    value: Any = 1
    for _ in range(5000):
        value = {"list": [value], "tuple": (value,), "dict": {"x": value}}[kind]
    target = tmp_path / "record.json"
    target.write_text("{}")
    with pytest.raises(Fail, match=r"cannot write record\.json"):
        write_json_atomic(target, value)
    assert target.read_text() == "{}"
    assert list(tmp_path.iterdir()) == [target]


def test_a_value_at_the_nesting_bound_round_trips(tmp_path: Path) -> None:
    """The deepest accepted value is written and read back; one more is not."""
    target = tmp_path / "record.json"
    value: Any = json.loads("[" * 200 + "]" * 200)
    write_json_atomic(target, value)
    assert read_json(target) == value
    with pytest.raises(Fail, match=r"cannot write record\.json"):
        write_json_atomic(target, [value])


def test_mark_done_refuses_a_deep_resume_file(
    build: Any, tmp_path: Path, capsys: Any
) -> None:
    """The operator's recovery command reports the file it cannot read."""
    pipe = build({"s": one_step()}, inputs={"run_number": 1})
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "s-task-r1.log").write_text("no signal\n")
    (run_dir / "resume.json").write_text(DEEP)
    argv = ["run", "--pipeline", str(pipe), "--repo", str(tmp_path)]
    assert main([*argv, "--mark-done", "s", "S_DONE"]) == EXIT_CONFIG
    assert "resume.json" in json.loads(capsys.readouterr().out)["error"]


def test_a_deep_rotation_file_is_refused(tmp_path: Path) -> None:
    """A rotation file that does not parse names the repair, at any depth."""
    rotation_file(tmp_path, "k").write_text(DEEP)
    with pytest.raises(Fail, match="does not parse"):
        load_rotation(tmp_path, "k")


def test_a_deep_overlay_is_refused(tmp_path: Path) -> None:
    """A harness overlay that does not parse is a config error, at any depth."""
    overlay = tmp_path / ".pipeline.jsonc"
    overlay.write_text(DEEP)
    with pytest.raises(Fail):
        read_jsonc(overlay)


def test_a_deep_repair_marker_reads_as_absent(tmp_path: Path) -> None:
    """The marker reader tolerates an unreadable marker, at any depth."""

    class _Run:
        run_dir = tmp_path

    (tmp_path / "repair.json").write_text(DEEP)
    assert read_marker(_Run()) is None


def test_a_deep_log_line_does_not_hide_the_signal() -> None:
    """A worker's log line cannot stop the engine from reading its signal."""
    text = 'S_DONE\n{"signal":' + DEEP + "}\n"
    assert find_signal(text, ["S_DONE"]) == "S_DONE"


def test_a_deep_artifact_is_not_empty(tmp_path: Path) -> None:
    """An artifact glide cannot parse still has content."""
    artifact = tmp_path / "findings.json"
    artifact.write_text(DEEP)
    assert artifact_is_empty(artifact) is False


def test_a_deep_session_listing_is_no_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unreadable session listing yields no sessions and no error."""

    def listing(*_args: Any, **_kwargs: Any) -> bytes:
        return DEEP.encode()

    monkeypatch.setattr("glide.harness.usage_read._run", listing)
    assert opencode_sessions(tmp_path, 0.0) == []


def test_a_deep_transcript_line_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One unreadable transcript line does not lose the calls around it."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    root = tmp_path / "home" / ".commandcode" / "projects" / cmd_project_slug(tmp_path)
    root.mkdir(parents=True)
    header = json.dumps({"type": "session", "name": "n", "cwd": str(tmp_path)})
    call = json.dumps({"usage": {"inputTokens": 7}, "model": "m"})
    (root / "a.jsonl").write_text("\n".join([header, DEEP, call]) + "\n")
    usage = read_cmd(tmp_path, 0.0, session_name="n")
    assert [entry.input_tokens for entry in usage.calls] == [7]
