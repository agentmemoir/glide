# Copyright 2026 Agent Memoir Developers (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Telling a person's keystroke from a terminal's noise.

The idle reminder holds off while a human is typing, because that human owns the
agent's input box. The hold was armed by *any* byte on stdin, and on an
unattended host that is the wrong test in two ways that both actually happen
there: the driver stops a step with a scripted ``send-keys C-c``, and a terminal
emits escape sequences on its own. Neither is a person, and both were delaying
the reminder to a finished agent for the length of the grace window.

Split into its own module because the answer is a small parser with a rule in it,
and :mod:`glide.ptypump` is already at its size ceiling.

## Does not own

The input path that calls this — :mod:`glide.ptypump`. The schedule the hold
gates — :mod:`glide.reminder`. Typing and the audit — :mod:`glide.nudge`.
"""

from __future__ import annotations

# Bytes a person actually presses: printable ASCII, plus the editing keys.
# Control bytes deliberately do not qualify.
OPERATOR_BYTES = frozenset({0x08, 0x09, 0x0A, 0x0D, 0x7F} | set(range(0x20, 0x7F)))

_ESC = 0x1B
_BEL = 0x07
_ST = b"\x1b\\"

# The introducer of a control sequence: '[' for CSI (arrow keys, Home, Insert)
# and 'O' for SS3 (function keys on some terminals). Parameters are digits, so
# the first printable byte is always the final one.
_CSI_INTRODUCERS = frozenset(b"[O]")

# An operating-system command — a title, a colour, a clipboard — is introduced
# by ']' and its payload is ordinary text, terminated by a BEL or by ST. It has
# no final byte, because its body legitimately contains printable characters.
_OSC_INTRODUCER = ord("]")

# A control sequence is bounded by a final byte in this range.
_FINALS = frozenset(range(0x40, 0x7F))


def _skip_sequence(data: bytes, start: int) -> int:
    """Return the index just past a control sequence beginning at ``start``.

    A malformed sequence is bounded rather than open-ended, so a stray escape can
    never make this scan the rest of the buffer and hide a person who really was
    at the keyboard.

    Args:
        data: The chunk being examined.
        start: Index of the ESC byte.

    Returns:
        The first index after the sequence, or the index after the introducer if
        the sequence is malformed.
    """
    index = start + 1
    if index >= len(data):
        return index
    introducer = data[index]
    if introducer == _OSC_INTRODUCER:
        return _skip_osc(data, index)
    if introducer not in _CSI_INTRODUCERS:
        return index
    index += 1
    while index < len(data) and data[index] not in _FINALS:
        index += 1
    return min(index + 1, len(data))


def _skip_osc(data: bytes, index: int) -> int:
    """Return the index just past an operating-system command.

    Args:
        data: The chunk being examined.
        index: Index of the ']' introducer.

    Returns:
        The first index after the terminator, or the buffer's end.
    """
    bell = data.find(b"\x07", index)
    st = data.find(_ST, index)
    if bell < 0:
        return len(data) if st < 0 else st + 2
    if st < 0:
        return bell + 1
    return bell + 1 if bell < st else st + 2


def counts_as_operator(data: bytes) -> bool:
    """Whether a chunk of input is a person's keystroke.

    Control sequences are removed first, because their *parameters* are
    printable: the bytes of an arrow key, ``ESC [ A``, include ``[`` and ``A``,
    so a naive printable-byte test reads a terminal's arrow press as a person
    typing. That is the mistake this module exists to prevent.

    Pure, so the rule is testable without a pty.

    Args:
        data: One chunk read from the operator's stdin.

    Returns:
        Whether the chunk should count as the operator being present.
    """
    index = 0
    while index < len(data):
        byte = data[index]
        if byte == _ESC:
            index = _skip_sequence(data, index)
            continue
        if byte in OPERATOR_BYTES:
            return True
        index += 1
    return False


__all__ = ["OPERATOR_BYTES", "counts_as_operator"]
