# Copyright 2026 Agent Memoir Developers (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Tests for the console-capture channel.

The run log is the record. The console capture is the second channel, and it
needs cleaning before the signal scan can read it: a TUI emits ANSI escapes and
carriage-return redraws, and a signal wrapped in either must still route.

Split from ``test_signals.py`` because the capture is its own input path with
its own failure modes.
"""

from __future__ import annotations

from glide.signals import clean_mirror, find_signal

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
