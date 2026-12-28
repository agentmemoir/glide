# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""What a run records and prints about a hook that is written as one string.

Source: `glide/hooks.py` (`program_name`) and `glide/hookrun.py`. A string is one
item, so its arguments are in the item that names the program. No hook here needs a
temporary directory that can run a program: each one is absent, or is a link to an
installed program.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any

import pytest

from conftest import run_args, run_for, stub_engine
from glide.cliparse import EXIT_CONFIG, EXIT_OK
from glide.errors import HookMissing, HookRefused
from glide.hookrun import run_hook
from glide.hooks import command_hash, resolve_hooks
from glide.runner_app import execute
from steps import one_step

ARGUMENT = "--channel=argument-text"


@pytest.mark.parametrize(
    ("point", "code"),
    [("pre_run", EXIT_CONFIG), ("pre_step", EXIT_CONFIG), ("post_run", EXIT_OK)],
)
@pytest.mark.parametrize("program", ["absent-notify", "scripts/absent.sh"])
def test_a_run_keeps_the_program_and_not_the_arguments(
    build: Any,
    monkeypatch: pytest.MonkeyPatch,
    capfd: pytest.CaptureFixture[str],
    point: str,
    code: int,
    program: str,
) -> None:
    """Neither output stream and no run file holds the argument text."""
    stub_engine(monkeypatch)
    run = run_for(build({"s": one_step()}))
    run.hooks = resolve_hooks({point: f"{program} {ARGUMENT}"}, Path("absent.toml"))
    assert execute(run, run_args()) == code
    out, err = capfd.readouterr()
    assert f"{program!r} could not be run" in out
    kept = [path.read_text() for path in run.run_dir.rglob("*") if path.is_file()]
    assert kept
    assert not [text for text in (out, err, *kept) if ARGUMENT in text]


def test_a_recorded_hook_names_its_program_and_hashes_the_whole(
    tmp_path: Path,
) -> None:
    """The hash still tells two commands of one program apart."""
    command = f"absent-notify {ARGUMENT}"
    record = run_hook(
        resolve_hooks({"on_blocked": command}), "on_blocked", {}, cwd=tmp_path
    )
    assert record.command == ["absent-notify"]
    assert record.command_sha256 == command_hash((command,))


@pytest.mark.parametrize("on_path", [False, True])
def test_a_program_with_a_space_that_runs_is_named_whole(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, on_path: bool
) -> None:
    """Found as a path from the working directory, or on ``PATH``."""
    installed = shutil.which("true")
    assert installed is not None
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "my true").symlink_to(installed)
    command = "bin/my true"
    if on_path:
        command = "my true"
        monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}{os.pathsep}{os.defpath}")
    record = run_hook(
        resolve_hooks({"post_run": command}), "post_run", {}, cwd=tmp_path
    )
    assert record.exit_code == 0
    assert record.command == [command]


def test_a_program_with_a_space_that_is_refused_is_named_whole(
    tmp_path: Path,
) -> None:
    """The file is there, and it has no execute permission."""
    program = tmp_path / "my hook.sh"
    program.write_text("")
    program.chmod(0o600)
    with pytest.raises(HookRefused) as caught:
        run_hook(resolve_hooks({"pre_run": str(program)}), "pre_run", {}, cwd=tmp_path)
    assert caught.value.command == str(program)


def test_a_missing_working_directory_is_still_named(tmp_path: Path) -> None:
    """The reason names the directory, because the program is not what is absent."""
    absent = tmp_path / "absent"
    with pytest.raises(HookMissing, match=str(absent)):
        run_hook(resolve_hooks({"pre_run": "true"}), "pre_run", {}, cwd=absent)


def test_arguments_longer_than_a_file_name_are_left_out(tmp_path: Path) -> None:
    """The look for a file of that name does not fail on its length."""
    command = f"scripts/absent.sh {'x' * 5000}"
    record = run_hook(
        resolve_hooks({"post_run": command}), "post_run", {}, cwd=tmp_path
    )
    assert record.command == ["scripts/absent.sh"]
    assert "xxx" not in str(record.error)


@pytest.mark.parametrize("point", ["pre_run", "post_run"])
@pytest.mark.parametrize(
    "command",
    [
        "CHANNEL=argument-text absent-notify",
        "CHANNEL=argument-text",
        ["CHANNEL=argument-text", "absent-notify"],
    ],
)
def test_a_leading_assignment_is_named_without_its_value(
    build: Any,
    monkeypatch: pytest.MonkeyPatch,
    capfd: pytest.CaptureFixture[str],
    point: str,
    command: str | list[str],
) -> None:
    """Neither output stream and no run file holds the value, in either form."""
    stub_engine(monkeypatch)
    run = run_for(build({"s": one_step()}))
    run.hooks = resolve_hooks({point: command}, Path("absent.toml"))
    execute(run, run_args())
    out, err = capfd.readouterr()
    assert "'CHANNEL=...' could not be run" in out
    kept = [path.read_text() for path in run.run_dir.rglob("*") if path.is_file()]
    assert kept
    assert not [text for text in (out, err, *kept) if "argument-text" in text]


def test_a_program_with_an_equals_sign_that_exists_is_named_whole(
    tmp_path: Path,
) -> None:
    """The text after the sign is part of the name."""
    program = tmp_path / "mode=fast.sh"
    program.write_text("")
    program.chmod(0o600)
    with pytest.raises(HookRefused) as caught:
        run_hook(
            resolve_hooks({"pre_run": [str(program)]}), "pre_run", {}, cwd=tmp_path
        )
    assert caught.value.command == str(program)


def test_an_error_says_when_the_name_was_cut(tmp_path: Path) -> None:
    """The named program may exist, so the error says what to change."""
    (tmp_path / "notify.sh").write_text("")
    hint = "cut at its first space, so write the hook as a list"
    cut = resolve_hooks({"post_run": f"./notify.sh {ARGUMENT}"})
    record = run_hook(cut, "post_run", {}, cwd=tmp_path)
    assert hint in str(record.error)
    assert ARGUMENT not in str(record.error)
    whole = resolve_hooks({"post_run": ["./absent.sh", ARGUMENT]})
    assert hint not in str(run_hook(whole, "post_run", {}, cwd=tmp_path).error)


def test_a_string_of_spaces_is_not_a_crash(tmp_path: Path) -> None:
    """It holds no word to name, and it fails as a command that is not there."""
    with pytest.raises(HookMissing):
        run_hook(resolve_hooks({"pre_run": " "}), "pre_run", {}, cwd=tmp_path)
