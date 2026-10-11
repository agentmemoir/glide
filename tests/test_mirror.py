# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Tests for the console-capture channel.

The run log is the record. The console capture is the second channel, and it
needs cleaning before the signal scan can read it: a TUI emits ANSI escapes and
carriage-return redraws, and a signal wrapped in either must still route.

Split from ``test_signals.py`` because the capture is its own input path with
its own failure modes.
"""

from __future__ import annotations

from pathlib import Path

from glide.runlog import mirror_signal
from glide.signals import clean_mirror, find_console_signal, find_signal

NONCE = "9f3a2b1c"


class TestMirror:
    """Console capture cleaning, before the signal scan reads it."""

    def test_ansi_escapes_are_stripped(self) -> None:
        """TUI output carries colour escapes."""
        assert clean_mirror("\x1b[32mDONE a1b2c3d4\x1b[0m\r\n") == "DONE a1b2c3d4\n"

    def test_carriage_returns_are_stripped_not_emulated(self) -> None:
        """A redrawn line leaves carriage returns, and the engine strips them.

        The engine removes the ``\\r`` rather than replaying the terminal, so a
        redrawn line concatenates instead of showing only its last segment. That is
        deliberate: replaying redraws would mean modelling a terminal, and the only
        property the signal scan needs is that a carriage return cannot hide a
        signal. Both are asserted below.
        """
        assert clean_mirror("progress 50%\rprogress 100%\n") == (
            "progress 50%progress 100%\n"
        )
        assert (
            find_signal(
                clean_mirror(f"working\r\nSTEP_DONE {NONCE}\r\n"), ["STEP_DONE"], NONCE
            )
            == f"STEP_DONE {NONCE}"
        )

    def test_osc_sequences_are_stripped(self) -> None:
        """A terminal title sequence is not printable text."""
        assert clean_mirror("\x1b]0;title\x07DONE\n") == "DONE\n"

    def test_signal_survives_cleaning(self) -> None:
        """A signal wrapped in escapes must still route."""
        assert (
            find_signal(clean_mirror(f"\x1b[32mDONE {NONCE}\x1b[0m"), ["DONE"], NONCE)
            == f"DONE {NONCE}"
        )

    def test_bytes_input_is_decoded_lossily(self) -> None:
        """Raw capture bytes decode without raising on invalid UTF-8."""
        assert clean_mirror(b"DONE \xff\n") == "DONE \ufffd\n"


class TestConsoleSignal:
    """A signal rendered by a TUI, where cleaning deletes the separators.

    The run-log scanner anchors at the start of a line. A TUI positions each
    token with cursor escapes and rarely emits a newline, so the signal sits
    mid-stream and the deleted escape can also join the word and the nonce.
    """

    def test_joined_word_and_nonce_are_found(self) -> None:
        capture = f"\x1b[6;6HDEVELOPER_DONE\x1b[21;6H{NONCE} "
        assert find_console_signal(capture, ["DEVELOPER_DONE"], NONCE) == (
            f"DEVELOPER_DONE {NONCE}"
        )

    def test_separated_tokens_are_found(self) -> None:
        capture = f"working DEVELOPER_DONE {NONCE}"
        assert find_console_signal(capture, ["DEVELOPER_DONE"], NONCE) == (
            f"DEVELOPER_DONE {NONCE}"
        )

    def test_nonce_far_from_the_word_is_not_a_signal(self) -> None:
        """The task text names the word and, elsewhere, the nonce."""
        capture = f"DEVELOPER_DONE write it at the very end {NONCE}"
        assert find_console_signal(capture, ["DEVELOPER_DONE"], NONCE) is None

    def test_wrong_nonce_is_ignored(self) -> None:
        assert (
            find_console_signal("DEVELOPER_DONE 00000000", ["DEVELOPER_DONE"], NONCE)
            is None
        )

    def test_end_step_token_is_found(self) -> None:
        capture = f"\x1b[6;6HFINALIZE_DONE\x1b[21;6H{NONCE} "
        assert find_console_signal(capture, None, NONCE) == f"FINALIZE_DONE {NONCE}"

    def test_blocked_is_not_a_console_signal(self) -> None:
        """A blocked word on the console never closes the step.

        Source: issue #17. The run log is the only source of a blocked
        completion; ``*_BLOCKED`` needs no nonce, so accepting one from the
        console would let text the agent did not write end the step. The
        run-log side is pinned by ``test_signals.py``.
        """
        assert (
            find_console_signal(
                "DEVELOPER_BLOCKED: no database", ["DEVELOPER_DONE"], NONCE
            )
            is None
        )
        assert (
            find_console_signal(
                f"stopping DEVELOPER_BLOCKED {NONCE}",
                ["DEVELOPER_DONE", "DEVELOPER_BLOCKED"],
                NONCE,
            )
            is None
        )

    def test_echoed_tool_output_blocked_is_not_a_signal(self) -> None:
        """A tool result echoed in the console is not the agent's signal.

        The shape is a field value ending in ``BLOCKED:``: text a helper
        printed, not a line the agent wrote.
        """
        capture = '"result": "sync BLOCKED: the index holds staged changes"'
        assert find_console_signal(capture, ["FINALIZE_DONE"], NONCE) is None

    def test_echoed_prompt_blocked_is_not_a_signal(self) -> None:
        """The task prompt names the blocked form, and the TUI echoes it."""
        capture = (
            "(or your full `DEVELOPER_BLOCKED: ...` line instead, which needs no nonce)"
        )
        assert find_console_signal(capture, ["DEVELOPER_DONE"], NONCE) is None

    def test_blocked_word_in_prose_is_not_a_signal(self) -> None:
        """The agent may name the blocked word while saying it did not fire."""
        capture = "(not open), so no DEVELOPER_BLOCKED trigger there. Let me"
        assert (
            find_console_signal(capture, ["DEVELOPER_DONE", "DEVELOPER_BLOCKED"], NONCE)
            is None
        )

    def test_mirror_signal_finds_a_console_only_signal(self, tmp_path: Path) -> None:
        """The capture is the fallback when the run log never got the signal."""
        log = tmp_path / "s-task-r1.log"
        log.write_text("working\n")
        tui = tmp_path / "s-task-r1.tui.log"
        tui.write_text(f"\x1b[6;6HSTEP_DONE\x1b[21;6H{NONCE} ")
        assert mirror_signal(log.read_text(), tui, ["STEP_DONE"], NONCE) == (
            f"STEP_DONE {NONCE}"
        )
