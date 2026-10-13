# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""What each command writes to each stream.

The contract is one sentence and it is absolute: **stdout is always
machine-readable JSON; operator prose goes to stderr.** Six kinds of code broke
it, and the primary command was one of them; each is pinned here.

The preview wrote its step blocks and its success line to stdout, so a CI job that
followed the documented contract raised on a dry run. `glide run` with no
`--pipeline` wrote a bare sentence to stderr and nothing at all to stdout, and so
did four other refusal paths, including argparse's own usage errors. A live run
printed the step banner and the harness console to stdout before the payload. And
a pipeline path that could not be read raised out of the command before any
payload existed.

A contract with exceptions is not a contract, so this file also pins the two live
writers — the banner and the console echo — and drives one real run end to end.
"""

from __future__ import annotations

import json
import sys
from argparse import Namespace
from pathlib import Path
from typing import Any

import pytest

from glide.attach import restore_terminal, run_plain
from glide.cli import main as cli_main
from glide.cliparse import EXIT_CONFIG, EXIT_TERMINAL
from glide.invoke import banner
from glide.ptyrun import echo_target
from glide.render import render_task
from glide.runner_app import preview
from steps import one_step
from test_authority import build_run


def preview_args(**overrides: Any) -> Namespace:
    """Return the parsed-argument shape ``preview`` reads.

    Args:
        **overrides: Attributes to replace.

    Returns:
        The namespace, with every flag a preview consults defaulted to off.
    """
    values: dict[str, Any] = {
        "customize_harness": False,
        "show_prompts": False,
        "fresh": False,
    }
    values.update(overrides)
    return Namespace(**values)


class _Recording:
    """A stream stand-in that remembers bytes and reports a terminal state."""

    def __init__(self, tty: bool = False) -> None:
        """Start empty.

        Args:
            tty: Whether the stream should report itself as a terminal.
        """
        self.written = b""
        self._tty = tty
        self.buffer = self

    def isatty(self) -> bool:
        """Report the configured terminal state."""
        return self._tty

    def write(self, data: bytes) -> int:
        """Record bytes, as a binary stream would."""
        self.written += data
        return len(data)

    def flush(self) -> None:
        """Match the binary-stream interface."""


class TestDryRunOutput:
    """A preview keeps stdout machine-readable."""

    def test_stdout_is_a_json_payload(
        self, build: Any, tmp_path: Path, all_installed: Path, capsys: Any
    ) -> None:
        """A script that parses stdout as JSON must survive a dry run.

        This is the reported break: the preview wrote prose to stdout, so
        ``json.loads`` on a dry run raised instead of returning a plan.
        """
        run = build_run(build, {"s": one_step()}, tmp_path)
        assert preview(run, preview_args()) == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["state"] == "dry_run"
        assert [row["step"] for row in payload["steps"]] == ["s"]

    def test_the_payload_names_no_run_and_no_file(
        self, build: Any, tmp_path: Path, all_installed: Path, capsys: Any
    ) -> None:
        """A preview writes nothing, so it must advertise nothing.

        A ``run_id`` or a task path in the payload invites a reader to open a
        directory or a file that the preview never created.
        """
        run = build_run(build, {"s": one_step()}, tmp_path)
        preview(run, preview_args())
        payload = json.loads(capsys.readouterr().out)
        assert "run_id" not in payload
        assert "task_file" not in payload["steps"][0]

    def test_the_report_is_prose_on_stderr(
        self, build: Any, tmp_path: Path, all_installed: Path, capsys: Any
    ) -> None:
        """The human report must still be readable, just on the other stream."""
        run = build_run(build, {"s": one_step()}, tmp_path)
        preview(run, preview_args())
        err = capsys.readouterr().err
        assert "===== step s =====" in err
        assert "planned: " in err
        assert "dry-run ok: pipeline validates, all steps render" in err

    def test_a_previewed_prompt_is_displayed_not_payloaded(
        self, build: Any, tmp_path: Path, all_installed: Path, capsys: Any
    ) -> None:
        """``--show-prompts`` is the largest preview text, and it stays on stderr.

        The prompt is the one thing a preview can put on the screen, so if any
        prose reached stdout it would be this.
        """
        run = build_run(build, {"s": one_step()}, tmp_path)
        preview(run, preview_args(show_prompts=True))
        captured = capsys.readouterr()
        row = json.loads(captured.out)["steps"][0]
        prompt = render_task(run, "s", harness_name=row["display"])
        assert prompt
        assert prompt in captured.err
        assert prompt not in captured.out
        assert "prompt" not in row

    def test_the_payload_shape_does_not_change_with_a_display_flag(
        self, build: Any, tmp_path: Path, all_installed: Path, capsys: Any
    ) -> None:
        """A display flag changes the screen, not the contract.

        If showing the prompt grew the payload, every consumer would have to know
        about a flag that exists for the person reading the terminal.
        """
        run = build_run(build, {"s": one_step()}, tmp_path)
        preview(run, preview_args())
        plain = json.loads(capsys.readouterr().out)["steps"][0]
        preview(run, preview_args(show_prompts=True))
        shown = json.loads(capsys.readouterr().out)["steps"][0]
        assert sorted(plain) == sorted(shown)
        assert plain["prompt_bytes"] > 0


class TestConfigErrorOutput:
    """A refusal is a payload too, not a bare sentence."""

    def test_every_pipeline_command_answers_the_same_way(self, capsys: Any) -> None:
        """All four pipeline subcommands answer a missing --pipeline with a payload.

        ``run``, ``selftest``, ``doctor`` and ``check-workers`` all take an
        optional ``--pipeline``, so a script must not have to handle one of them
        differently from the other three.
        """
        for command in ("run", "selftest", "doctor", "check-workers"):
            assert cli_main([command]) == EXIT_CONFIG
            captured = capsys.readouterr()
            payload = json.loads(captured.out)
            assert payload["state"] == "config_error"
            assert "--pipeline" in payload["error"]
            assert "--pipeline" in captured.err


class TestUsageErrorOutput:
    """A usage error is a config error, so it carries a payload too."""

    def test_a_refused_command_line_still_writes_json(self, capsys: Any) -> None:
        """argparse's own refusal must not be an empty stdout.

        These are the paths that never reach the engine, so they were the last
        place a script saw a bare usage line and no payload.
        """
        for argv in (
            [],
            ["--nonsense"],
            ["run", "--bogus"],
            ["run", "--customize-harness", "--doctor"],
        ):
            with pytest.raises(SystemExit) as exit_info:
                cli_main(argv)
            assert exit_info.value.code == EXIT_CONFIG
            captured = capsys.readouterr()
            payload = json.loads(captured.out)
            assert payload["state"] == "config_error"
            assert "usage" in captured.err


class TestLiveRunStreams:
    """A run that starts harnesses keeps stdout for the payload alone."""

    def test_the_step_banner_is_stderr_only(self, capsys: Any) -> None:
        """The banner is prose for a person watching, so it is stderr.

        It printed to stdout before every step of every run, which is what broke
        a piping host script on the primary command.
        """
        banner(
            "opencode",
            "opencode:x",
            Path("/t/s-task-r1.md"),
            Path("/t/s-task-r1.log"),
            [("cmd", "cmd")],
        )
        captured = capsys.readouterr()
        assert captured.out == ""
        assert "STEP" in captured.err
        assert "s-task-r1" in captured.err

    def test_the_child_console_goes_to_stderr(self, tmp_path: Path, capfd: Any) -> None:
        """A plain spawn keeps the agent's console off the machine stream.

        Run at the descriptor level, because the child writes to the inherited
        descriptor and not through Python's own stream objects.
        """
        log = tmp_path / "s-task-r1.log"
        body = f"print('console noise'); open({str(log)!r}, 'w').write('done\\n')"
        run_plain([sys.executable, "-c", body], log, None, None, None, None)
        captured = capfd.readouterr()
        assert "console noise" not in captured.out
        assert "console noise" in captured.err

    def test_the_pty_echo_defaults_to_stderr(self) -> None:
        """The console echo follows the prose stream unless asked otherwise."""
        assert echo_target(None) == sys.stderr.fileno()
        assert echo_target(7) == 7

    def test_the_terminal_restore_goes_to_the_console_stream(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Terminal escape bytes must not land on the payload stream.

        Mouse reporting is enabled through the echoed console, so it is turned
        back off on the same stream. Writing it to stdout would send escape bytes
        to whatever parses the payload.
        """
        err = _Recording(tty=True)
        out = _Recording(tty=True)
        monkeypatch.setattr(sys, "stderr", err)
        monkeypatch.setattr(sys, "stdout", out)
        restore_terminal()
        assert err.written.startswith(b"\x1b[?")
        assert out.written == b""

    def test_a_real_run_writes_one_json_document(
        self, build: Any, fake_path: Any, tmp_path: Path, capfd: Any
    ) -> None:
        """Drive the whole command, as a host script would, and parse stdout.

        The writer tests above pin one stream each. This drives the real entry
        point with a harness on PATH, so a fourth writer cannot re-break the
        contract without failing a test.
        """
        binaries = fake_path("opencode")
        (binaries / "opencode").write_text("#!/bin/sh\necho CONSOLE NOISE\nexit 0\n")
        pipe = build({"s": one_step()})
        code = cli_main(
            [
                "run",
                "--pipeline",
                str(pipe),
                "--input",
                "run_number=1",
                "--repo",
                str(tmp_path / "repo"),
            ]
        )
        captured = capfd.readouterr()
        payload = json.loads(captured.out)
        assert code == EXIT_CONFIG
        assert payload["state"] == "config_error"
        assert "CONSOLE NOISE" not in captured.out
        assert "CONSOLE NOISE" in captured.err
        assert "STEP" not in captured.out


class TestUnreadablePipeline:
    """A pipeline path that cannot be read answers with a payload, not a traceback."""

    def test_a_missing_pipeline_file_is_a_payload(
        self, capsys: Any, tmp_path: Path
    ) -> None:
        """A mistyped path is the most common mistake, so it must parse.

        ``read_text`` raised out of the command before any payload was written, so
        a host script saw a traceback and an empty stdout.
        """
        missing = str(tmp_path / "absent.yaml")
        for command in ("run", "selftest", "doctor"):
            assert cli_main([command, "--pipeline", missing]) == EXIT_CONFIG
            payload = json.loads(capsys.readouterr().out)
            assert payload["state"] == "config_error"
            assert "cannot read" in payload["error"]
        assert cli_main(["check-workers", "--pipeline", missing]) == EXIT_TERMINAL
        report = json.loads(capsys.readouterr().out)
        assert report["ok"] is False
        assert "cannot read" in report["errors"][0]


class TestCommandsWithoutAHarness:
    """Every command that can answer without a harness writes one JSON document.

    The live path is pinned above by its two writers. These are the commands that
    answer by themselves, so a host script sees the same contract on each.
    """

    def test_each_command_writes_one_json_document(self, capsys: Any) -> None:
        """One command, one document, no leading prose."""
        for argv in (
            ["--version"],
            ["fuzz", "--trials", "1"],
            ["check-workers", "--pipeline", "examples/pipeline.yaml"],
        ):
            assert cli_main(argv) == 0
            captured = capsys.readouterr()
            assert json.loads(captured.out)
