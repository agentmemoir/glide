# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The size of the screen a harness paints into.

The engine reads the row count from the pty it owns, so the read of a screen is
bounded by a real number of rows and not by a guess. A test has no
terminal to inherit a size from, so it gives the pty one, and the harness
paints a frame of exactly that many rows.

The size is a constant rather than a fact about the host, so a test always
says how tall the screen it models is.
"""

from __future__ import annotations

import fcntl
import struct
import termios

# The height of the screen a test harness paints into, in rows. Twenty-four is
# the common terminal height, and the frame a harness draws is this tall.
SCREEN_ROWS = 24

# The width of the same screen, in columns. The engine reads the rows only, but
# a window without a width is not a window.
SCREEN_COLS = 80


def set_window_size(master: int, rows: int, cols: int) -> None:
    """Give a pty a window, so the engine can learn how tall a screen is.

    Args:
        master: The pty master descriptor.
        rows: The number of rows.
        cols: The number of columns.
    """
    fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))


__all__ = ["SCREEN_COLS", "SCREEN_ROWS", "set_window_size"]
