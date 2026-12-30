# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Tests for the line a cursor step prints when its harness id has an effort.

The ``agent`` binary has no effort option, so an ``@effort`` suffix has no
effect. The adapter names the suffix on stderr, because a silent drop is a
wrong action the operator cannot see. The command is still built: the line
warns, and it never refuses the id.
"""

from __future__ import annotations

import pytest

from glide.harness.launch import build_launch, resolve_harness


class TestCursorEffortSuffix:
    """The suffix is named on stderr, and the command matches the plain one."""

    def test_the_suffix_is_named_and_the_command_is_built(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """The command is the same as without the suffix, and stderr says why."""
        cmd = build_launch(resolve_harness("cursor:m@high"), "PTR").cmd
        assert cmd == ["agent", "--model", "m", "PTR"]
        err = capsys.readouterr().err
        assert "@high" in err
        assert "no effect" in err

    def test_an_id_without_a_suffix_prints_nothing(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """A plain cursor step stays quiet, so the line is not noise on every run."""
        build_launch(resolve_harness("cursor:m"), "PTR")
        assert capsys.readouterr().err == ""
