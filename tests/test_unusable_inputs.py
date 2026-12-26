# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""An unreadable or wrongly shaped input ends the command with a config error.

Sources: ``glide/rotation.py``, ``glide/markdone.py``, ``glide/runprep.py``,
``glide/pipeline.py``, ``glide/stage.py``, ``glide/headpin.py``, ``glide/hooks.py``,
``glide/workercheck.py``. Regression tests for glide issue #218: these inputs
used to end the command with a traceback, or were not refused by name.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from builders import HARNESS_A, resume_of, write_stage
from conftest import stub_engine
from glide.cli import main
from glide.cliparse import EXIT_CONFIG, EXIT_OK
from glide.rotation import rotation_file, rotation_key_for
from steps import one_step

NOT_UTF8 = b"\xff\xfe{}"
PLAN = json.dumps({"version": 1, "steps": {"s": {"harness": HARNESS_A}}})


@pytest.fixture
def seen(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Stub the harness, and return the list of the harnesses launched."""
    return stub_engine(monkeypatch)


@pytest.fixture
def pipe(build: Any, tmp_path: Path, seen: list[str]) -> Path:
    """Build a one-step pipeline whose run is stopped at its step."""
    path: Path = build({"s": one_step()}, inputs={"run_number": 1})
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "resume.json").write_text('{"current": "s"}')
    (run_dir / "harnesses.json").write_text(PLAN)
    (run_dir / "s-task-r1.md").write_text("Do the work.\n")
    (run_dir / "s-task-r1.log").write_text("worked, but never signalled\n")
    return path


def refusal(pipe: Path, capsys: Any, *flags: str) -> str:
    """Run the command, require the config-error contract, and return the message."""
    argv = ["run", "--pipeline", str(pipe), "--repo", str(pipe.parent.parent), *flags]
    assert main(argv) == EXIT_CONFIG
    payload = json.loads(capsys.readouterr().out)
    assert payload["state"] == "config_error"
    return str(payload["error"])


@pytest.mark.parametrize("flag", ["--resume", "--fresh"])
def test_a_rotation_file_that_is_not_utf8(
    pipe: Path, tmp_path: Path, seen: list[str], capsys: Any, flag: str
) -> None:
    """The run stops before a harness starts, and the file is left as it was."""
    path = rotation_file(tmp_path, rotation_key_for(pipe.resolve()))
    path.write_bytes(NOT_UTF8)
    assert path.name in refusal(pipe, capsys, flag)
    assert path.read_bytes() == NOT_UTF8
    assert seen == []


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("outputs", 1),
        ("visits", 1),
        ("visits", {"s": "x"}),
        ("harness_use", 1),
        ("transcript", 1),
        ("events", 1),
        ("prev_step", ["a"]),
    ],
)
def test_mark_done_with_a_wrong_resume_field(
    pipe: Path, tmp_path: Path, capsys: Any, field: str, value: object
) -> None:
    """The recovery is refused before it changes the run log or the resume state."""
    run_dir = tmp_path / "run"
    resume = {"current": "s", field: value}
    (run_dir / "resume.json").write_text(json.dumps(resume))
    log = (run_dir / "s-task-r1.log").read_text()
    error = refusal(pipe, capsys, "--mark-done", "s", "S_DONE")
    assert "resume.json" in error
    assert field in error
    assert resume_of(run_dir) == resume
    assert (run_dir / "s-task-r1.log").read_text() == log


def test_mark_done_with_an_unreadable_run_log(
    pipe: Path, tmp_path: Path, capsys: Any
) -> None:
    """A run log that cannot be read is named, as one that cannot be written is."""
    log = tmp_path / "run" / "s-task-r1.log"
    log.unlink()
    log.mkdir()
    assert log.name in refusal(pipe, capsys, "--mark-done", "s", "S_DONE")


def test_mark_done_with_a_task_file_that_is_not_utf8(
    pipe: Path, tmp_path: Path
) -> None:
    """The task text is only hashed for the event, so its bytes do not stop a run."""
    (tmp_path / "run" / "s-task-r1.md").write_bytes(NOT_UTF8)
    argv = ["run", "--pipeline", str(pipe), "--repo", str(tmp_path)]
    assert main([*argv, "--mark-done", "s", "S_DONE"]) == EXIT_OK


def test_a_run_record_that_cannot_be_read(
    pipe: Path,
    tmp_path: Path,
    seen: list[str],
    capsys: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The run may have finished, so nothing runs and its outcome stays on disk."""
    run_dir = tmp_path / "run"
    (run_dir / "run.json").write_text('{"state": "completed"}')
    (run_dir / "result.json").write_text('{"state": "done"}')
    real = Path.read_text

    def read_text(self: Path, *args: Any, **kwargs: Any) -> str:
        """Refuse the run record, as a mode without read permission does."""
        if self.name == "run.json":
            raise PermissionError(13, "Permission denied", str(self))
        return real(self, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "read_text", read_text)
        error = refusal(pipe, capsys)
    assert "run.json unreadable" in error
    assert "--fresh" in error
    assert (run_dir / "result.json").read_text() == '{"state": "done"}'
    assert seen == []


YAML_TEXTS = pytest.mark.parametrize(
    "text",
    [
        "[" * 3000,
        "2001-99-99",
        "!!bool x",
        "!!int ''",
        "!!timestamp x",
        "1:" * 999 + "1.5",
    ],
    ids=["deep", "date", "bool", "int", "timestamp", "float"],
)


@YAML_TEXTS
def test_a_pipeline_yaml_the_parser_cannot_decode(
    pipe: Path, capsys: Any, text: str
) -> None:
    """The error names the pipeline file."""
    pipe.write_text(f"version: {text}\n")
    assert f"{pipe.name} does not parse" in refusal(pipe, capsys)


@YAML_TEXTS
def test_a_stage_yaml_the_parser_cannot_decode(
    pipe: Path, capsys: Any, text: str
) -> None:
    """The error names the stage file."""
    (pipe.parent / "stages" / "s.md").write_text(f"---\nname: {text}\n---\nbody\n")
    assert "s.md: frontmatter does not parse" in refusal(pipe, capsys)


@pytest.mark.parametrize("head", [["a"], {"a": 1}, 7])
def test_repin_head_with_a_recorded_commit_that_is_not_text(
    pipe: Path,
    tmp_path: Path,
    capsys: Any,
    monkeypatch: pytest.MonkeyPatch,
    head: object,
) -> None:
    """The refusal names the ledger and the step, and leaves the ledger unchanged."""

    def current(_repo: Path) -> str:
        """Report a commit for the scratch tree."""
        return "b" * 40

    monkeypatch.setattr("glide.headpin.git_head", current)
    ledger = tmp_path / "run" / "ledger.json"
    text = json.dumps({"steps": {"s": {"git_head": head}, "t": {"git_head": "a"}}})
    ledger.write_text(text)
    error = refusal(pipe, capsys, "--repin-head", "--repin-reason", "merged")
    assert "ledger.json" in error
    assert "'s'" in error
    assert ledger.read_text() == text


@pytest.mark.parametrize(
    "body", [NOT_UTF8, b"x = " + b"[" * 100_000], ids=["not-utf8", "deep"]
)
def test_a_hook_override_the_parser_cannot_decode(
    pipe: Path, tmp_path: Path, capsys: Any, body: bytes
) -> None:
    """The host-local override file is named like any other bad TOML."""
    override = tmp_path / "hooks.toml"
    override.write_bytes(body)
    assert override.name in refusal(pipe, capsys, "--hooks-override", str(override))


def test_a_worker_file_that_is_not_utf8_is_reported(pipe: Path, capsys: Any) -> None:
    """The worker check lists the file as a problem and ends its report."""
    stages = pipe.parent / "stages"
    write_stage(stages, "s.md", workers=["w.md"])
    (stages / "w.md").write_bytes(NOT_UTF8)
    assert main(["check-workers", "--pipeline", str(pipe)]) == 1
    report = json.loads(capsys.readouterr().out)
    assert "worker w.md cannot be read" in report["errors"][0]
