# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The --customize-harness refusal names subcommands as subcommands, not as flags."""

from __future__ import annotations

import pytest

from glide.cli import main


def test_refusal_names_subcommands_without_dashes(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit) as refused:
        main(["run", "--customize-harness", "--mark-done", "draft", "DRAFT_DONE"])
    err = capsys.readouterr().err

    assert refused.value.code == 2
    assert "--customize-harness applies only to a run that starts harnesses" in err
    assert "--mark-done" in err
    assert "subcommands fuzz, autoexit, nudgecheck, selftest, doctor" in err
    for subcommand in ("fuzz", "autoexit", "nudgecheck", "selftest", "doctor"):
        assert f"--{subcommand}" not in err
    assert "--check-workers" not in err
