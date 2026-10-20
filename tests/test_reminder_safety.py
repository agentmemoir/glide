# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Tests for what the idle reminder is allowed to do.

The scheduling of a reminder is in ``test_session.py``. This file is the half
that decides whether it is *safe* to send at all: the text must be incapable of
completing a step, and the console must not look like a dialog.

Every rule here exists because the failure is silent. A nudge that reads as a
signal ends the run early; a nudge typed into a confirmation answers it.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from glide.nudge import report
from glide.reminder import (
    IDLE_REMIND_TEXT,
    REMINDER_LOG_NAME,
    is_signal_safe,
    looks_like_prompt,
)
from glide.signals import find_signal

NONCE = "a1b2c3d4"


class TestReminderSafety:
    """The rules that keep a nudge from doing damage."""

    def test_the_text_is_signal_safe(self) -> None:
        """No token may end in BLOCKED. The console scan ignores a blocked
        token, so this rule is defence in depth.

        Source: reminder.py, "**The text is signal-safe.** It carries no nonce and
        no token ending in ``BLOCKED``."
        """
        assert is_signal_safe(IDLE_REMIND_TEXT)
        assert not any(t.endswith("BLOCKED") for t in IDLE_REMIND_TEXT.split())

    def test_the_text_cannot_complete_a_step(self) -> None:
        """The strongest form: the nudge is not a signal under any step's map."""
        for signals in (["DEVELOPER_DONE"], ["S_DONE"], None):
            assert find_signal(IDLE_REMIND_TEXT, signals, NONCE) is None

    def test_the_text_carries_no_nonce(self) -> None:
        """A nonce in the text would be echoed back as a signal token."""
        assert NONCE not in IDLE_REMIND_TEXT

    @pytest.mark.parametrize(
        "tail",
        [
            "Overwrite config? [y/N]",
            "Continue? (y/n)",
            "y/n",
            "Press any key to continue",
            "press enter",
        ],
    )
    def test_prompt_shaped_tails_are_skipped(self, tail: str) -> None:
        """The reminder is never typed into a dialog.

        Source: reminder.py, "A console tail that looks like a confirmation prompt
        is skipped: the reminder is never typed into a dialog. A false skip only
        costs a nudge, while a false send could answer a dialog."
        """
        assert looks_like_prompt(tail)

    @pytest.mark.parametrize(
        "tail",
        [
            "all tests passed, exiting",
            "wrote 3 findings to findings.json",
            "yes",
            "",
            "   ",
        ],
    )
    def test_ordinary_output_is_not_mistaken_for_a_prompt(self, tail: str) -> None:
        """The pattern is deliberately narrow, so prose is never skipped."""
        assert not looks_like_prompt(tail)

    def test_only_the_last_line_is_examined(self) -> None:
        """A prompt-shaped line long past is the agent's own output, not a dialog."""
        assert not looks_like_prompt("Overwrite config? [y/N]\nall done, exiting")


class TestReminderAudit:
    """Every delivered reminder is recorded, and never in the run log."""

    def test_the_audit_goes_to_a_run_level_sidecar(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """The run log is what the router scans; a nudge written there would be
        read as content the agent produced.

        The terminal belongs to the agent's own program, so the line stays out of
        it too.

        Source: nudge.py, "Goes to the sidecar only, never to stderr and never to
        the run log: the run log is what the router scans for a completion
        signal, and the terminal belongs to the agent's own program."
        """
        log = tmp_path / "s-task-r1.log"
        log.write_text("working, no signal\n")
        report(log, 1, 301.0, "NUDGE")
        assert (tmp_path / REMINDER_LOG_NAME).read_text().count("NUDGE") == 1
        assert "NUDGE" not in log.read_text()
        assert "NUDGE" not in capsys.readouterr().err

    def test_the_audit_survives_an_unwritable_directory(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """A failed audit must never disturb a running step.

        Source: nudge.py, "Best-effort throughout: a failed audit must never
        disturb a running step."
        """
        missing = tmp_path / "gone" / "s-task-r1.log"
        report(missing, 1, 1.0, "NUDGE")  # must not raise

    def test_the_audit_names_the_step_and_the_count(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """The sidecar is a diagnostic; it has to identify what it is about."""
        log = tmp_path / "s-task-r1.log"
        report(log, 2, 600.0, "NUDGE")
        out = (tmp_path / REMINDER_LOG_NAME).read_text()
        assert "s-task-r1.log" in out and "#2" in out and "600s" in out
