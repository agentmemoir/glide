# Copyright 2026 Agent Memoir Developers (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Which input counts as a person at the keyboard.

The idle reminder holds off while a human is typing, because that human owns the
agent's input box. The hold was armed by *any* byte on stdin, and on an
unattended host that is the wrong test: a scripted interrupt and a terminal's
escape sequence are not a person, and treating them as one delayed the reminder
to a finished agent for the length of the grace window.

## Does not own

The schedule the hold gates — :mod:`glide.reminder`. The input path that calls
this rule — :mod:`glide.ptypump`. Typing and the audit — :mod:`glide.nudge`.
"""

from __future__ import annotations

import pytest

from glide.operatorinput import counts_as_operator


class TestOperatorDetection:
    """A hold is only evidence of a human when the bytes look like typing."""

    @pytest.mark.parametrize(
        "data",
        [
            b"x",
            b"y",
            b"run the tests",
            b"3",
            b"!",
            b"~",
            b" ",  # space: a person pressed it
            b"\t",  # tab-completion
            b"\n",  # Enter
            b"\r",  # Enter, as a pty reports it
            b"\x7f",  # backspace
            b"\x08",  # backspace, as some terminals report it
        ],
    )
    def test_typing_arms_the_hold(self, data: bytes) -> None:
        """What a person actually presses counts as the operator being present."""
        assert counts_as_operator(data)

    def test_a_scripted_interrupt_does_not_arm_it(self) -> None:
        """The host driver stops a step with a scripted ``send-keys C-c``.

        A session being interrupted is the opposite of attended. Counting that
        byte as a keystroke held the reminder off for a step nobody was watching,
        which is the failure the grace window exists to prevent.

        Source: ptypump.py, "Only bytes that look like typing arm it. A scripted
        Ctrl-C ... is not someone at the keyboard."
        """
        assert not counts_as_operator(b"\x03")

    @pytest.mark.parametrize(
        "data",
        [
            b"\x1b",  # bare escape
            b"\x1b[A",  # arrow up
            b"\x1b[B",  # arrow down
            b"\x1b[2~",  # insert
            b"\x1bOP",  # F1, SS3 form
            b"\x1b]0;some title\x07",  # an operating-system title change
            b"\x04",  # Ctrl-D
            b"\x15",  # Ctrl-U, clear line
            b"\x00",  # NUL
        ],
    )
    def test_terminal_and_control_bytes_do_not_arm_it(self, data: bytes) -> None:
        """A terminal's control sequence is not a person either.

        This is the case a naive printable-byte test gets wrong, and it was wrong
        here first: ``ESC [ A`` contains ``[`` and ``A``, which are both
        printable, so a set-membership check reads an arrow key press as someone
        typing. The parameters have to be skipped, not filtered.
        """
        assert not counts_as_operator(data)

    def test_a_malformed_escape_cannot_claim_the_whole_chunk(self) -> None:
        """A stray escape must not swallow real typing behind it.

        Without a bound, an unterminated sequence would skip to the end of the
        buffer and hide a person who actually was at the keyboard. A bare escape
        followed by a letter is the ordinary case: a terminal sends ESC when a
        person presses Escape, and what follows is the next key they pressed.
        """
        assert counts_as_operator(b"\x1bx")

    def test_a_chunk_mixed_with_typing_still_counts(self) -> None:
        """A read can return a paste wrapped in a control sequence.

        The question is whether a person was at the keyboard, not whether the
        chunk was clean, so one real keystroke anywhere is enough.
        """
        assert counts_as_operator(b"\x1b[200~typed text\x1b[201~")

    def test_empty_input_is_not_an_operator(self) -> None:
        """An empty read is EOF bookkeeping, not attendance."""
        assert not counts_as_operator(b"")
