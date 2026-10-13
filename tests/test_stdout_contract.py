# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""What each command writes to each stream.

The contract is one sentence and it is absolute: **stdout is always
machine-readable JSON; operator prose goes to stderr.** Two commands broke it in
different ways.

The preview printed its step blocks and its success line to stdout, so a CI job
that followed the documented contract raised on a dry run. And `glide run` with no
`--pipeline` wrote a bare sentence to stderr and nothing at all to stdout, so the
same CI job read an empty stream for a config error.

Both are pinned here, because a contract with two exceptions is not a contract.
"""

from __future__ import annotations

import json
from argparse import Namespace
from pathlib import Path
from typing import Any

from glide.cli import main as cli_main
from glide.cliparse import EXIT_CONFIG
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
        assert payload["run_id"] == run.run_id
        assert [row["step"] for row in payload["steps"]] == ["s"]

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

    def test_a_previewed_prompt_stays_off_stdout(
        self, build: Any, tmp_path: Path, all_installed: Path, capsys: Any
    ) -> None:
        """``--show-prompts`` is the largest preview text and the easiest leak.

        The prompt is the one thing a preview can put on the screen, so if any
        prose reached stdout it would be this.
        """
        run = build_run(build, {"s": one_step()}, tmp_path)
        preview(run, preview_args(show_prompts=True))
        captured = capsys.readouterr()
        prompt = json.loads(captured.out)["steps"][0]["prompt"]
        assert prompt
        assert prompt in captured.err

    def test_the_payload_carries_no_prompt_by_default(
        self, build: Any, tmp_path: Path, all_installed: Path, capsys: Any
    ) -> None:
        """A payload must not grow to hold every rendered prompt unasked."""
        run = build_run(build, {"s": one_step()}, tmp_path)
        preview(run, preview_args())
        row = json.loads(capsys.readouterr().out)["steps"][0]
        assert "prompt" not in row
        assert row["prompt_bytes"] > 0


class TestConfigErrorOutput:
    """A refusal is a payload too, not a bare sentence."""

    def test_the_other_pipeline_commands_report_the_same_way(self, capsys: Any) -> None:
        """Every pipeline subcommand answers a missing --pipeline with a payload.

        ``run``, ``selftest``, and ``doctor`` all take an optional ``--pipeline``
        and check it themselves, so all three must report the same shape.
        """
        for command in ("selftest", "doctor"):
            assert cli_main([command]) == EXIT_CONFIG
            captured = capsys.readouterr()
            payload = json.loads(captured.out)
            assert payload["state"] == "config_error"
            assert "--pipeline" in payload["error"]
            assert "--pipeline" in captured.err

    def test_run_with_no_pipeline_writes_json_on_stdout(self, capsys: Any) -> None:
        """`glide run` with no --pipeline is a config error, and it says so.

        The sentence is on stderr for a person and the payload is on stdout for a
        script, which is the whole point of keeping the two streams separate.
        """
        assert cli_main(["run"]) == EXIT_CONFIG
        captured = capsys.readouterr()
        payload = json.loads(captured.out)
        assert payload["state"] == "config_error"
        assert "--pipeline" in payload["error"]
        assert "--pipeline" in captured.err
