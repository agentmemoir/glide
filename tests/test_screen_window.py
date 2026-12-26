# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Reading the agent's screen, and bounding that read to one screen.

The engine reads the current screen, not the end of the console stream, because
a full-screen program writes its status line at the start of every frame. That
read has one bound: a screen. The text after the last repaint is not a screen
when the program homes the cursor once and then patches cells, because every
row it ever drew is still in it, so a marker that scrolled off the top is still
in the text. Reading the whole of that text is what let a stale marker silence
the reminder and the recovery line, and the recovery line is the only
way back from a stall.

The height comes from the pty the engine owns, so the bound is a real number of
rows and not a guess.

## Does not own

The pty-driven console behaviour — :mod:`test_reminder_console`. The marker
pattern and the delivery — :mod:`glide.nudge`.
"""

from __future__ import annotations

import os
import pty

from glide.harness.launch import TASK_POINTER
from glide.nudge import current_screen, looks_busy, screen_busy
from glide.ptysession import screen_rows
from glide.signals import clean_mirror
from hostprobe import PTY_DENIAL, needs
from screenfix import SCREEN_COLS, SCREEN_ROWS, set_window_size


def test_a_marker_from_an_older_frame_does_not_count() -> None:
    """A marker that scrolled off the screen is history, not the current state.

    Two frames: the first shows a busy marker, the second does not. The current
    screen is the last frame, so the marker does not count.

    Source: test_reminder_gates.py, "A turn marker scrolled well up is
    history, not the current state."
    """
    busy_frame = "\x1b[2J\x1b[Hworking (esc to interrupt)\nbody\n> "
    capture = busy_frame + "\x1b[2J\x1b[Hall done\n> "
    assert not screen_busy(capture, alive=True, rows=SCREEN_ROWS)


def test_a_marker_that_scrolled_off_the_screen_does_not_count() -> None:
    """A marker above the screen is history, not the current state.

    The program painted a busy marker, then painted more of the screen, so the
    marker scrolled off the top. The text after the last repaint still holds
    it, because the program homes the cursor once and then keeps painting, so
    the read has to be bounded to the last screen of rows. Inside that bound
    the marker is gone, so it does not count and it cannot silence the
    reminder and the recovery line.

    Source: nudge.py, "Reading only the last ``rows`` lines is what keeps such
    a stale marker from silencing the reminder and the recovery line, which
    are the only way back from a stall."
    """
    capture = (
        "\x1b[Hworking (esc to interrupt)\n" + "filler\n" * 20 + "step 3 done\n" * 20
    )
    assert "esc to interrupt" in (current_screen(capture) or "")
    # The unbounded read still finds the marker; the bounded one does not.
    assert screen_busy(capture, alive=True, rows=0)
    assert not screen_busy(capture, alive=True, rows=SCREEN_ROWS)


def test_the_status_line_is_read_where_the_old_tail_read_missed_it() -> None:
    """A full-screen agent's status line is at the top of its screen.

    The old read took the last three lines of the console stream, so a status
    line at the top of a screen-sized frame was never seen and a working agent
    was called idle. The frame here is the size of a screen, so the old read
    misses the marker and the screen read finds it.

    Source: ptypump.py, "The current screen, not the end of the stream, says
    whether a turn is running", and test_reminder_gates.py, "The window is the
    last three lines".
    """
    frame = "\x1b[2J\x1b[Hworking (esc to interrupt)\n" + "filler\n" * 22 + "> "
    assert "esc to interrupt" in (current_screen(frame) or "")
    assert not looks_busy(clean_mirror(frame))
    assert screen_busy(frame, alive=True, rows=SCREEN_ROWS)


def test_the_screen_window_is_the_text_after_the_last_clear() -> None:
    """The screen is the last repaint, and a console with no repaint is a tail.

    A full-screen program writes its status line at the start of every frame,
    so the end of the stream is the bottom of the frame, while the status line
    is current on screen. A console that never repaints is line-oriented, so
    the last three lines are its screen.

    Source: ptypump.py, "The measure of idleness is the absence of run-log
    progress, not a still screen", and nudge.py, "A console still showing turn
    markers belongs to an agent that is mid-thought".
    """
    capture = "old\nesc to interrupt\n\x1b[2J\x1b[Hnew\n> "
    assert current_screen(capture) == "new\n> "
    assert screen_busy(
        "tool call: bash\nreading x\nall done", alive=True, rows=SCREEN_ROWS
    )
    assert not screen_busy(
        "tool call: bash\n" + "step\n" * 5 + "all done", alive=True, rows=SCREEN_ROWS
    )


def test_the_task_pointer_on_the_screen_is_not_a_turn_marker() -> None:
    """The console holds the agent's own text, and that text is not a marker.

    The engine hands the agent a pointer to its task file and the agent's
    program echoes it. A word that only looked like a turn marker would hold
    the reminder off for as long as the console kept growing, which is the
    failure this change exists to stop.

    Source: launch.py, "The harness never receives prompt text — only a short
    pointer to its task file, which it reads first."
    """
    pointer = TASK_POINTER.format(path="/run/step-task-r1.md")
    frame = "\x1b[2J\x1b[H" + pointer + "\n> "
    assert not screen_busy(frame, alive=True, rows=SCREEN_ROWS)


def test_the_screen_window_survives_a_hostile_console() -> None:
    """The console is written by another program, so its bytes are untrusted.

    Bytes that do not decode, and an escape cut in half, must both leave the
    engine able to read the screen.

    Source: SECURITY.md, "Treat it as data, never as instructions."
    """
    assert current_screen(b"\xff\xfe") is None
    assert current_screen("\x1b[2") is None
    assert not screen_busy(b"\x00\x1b[2J\x1b[H\xff", alive=True, rows=SCREEN_ROWS)


@needs(PTY_DENIAL)
def test_the_screen_height_comes_from_the_pty() -> None:
    """The engine learns how tall a screen is from the pty it owns.

    The pty's window is the terminal's own size, so the screen read is bounded
    by a real number of rows and not by a guess.

    Source: ptysession.py, "The window is the terminal the engine is attached
    to, copied into the pty by set_winsize, so it is how many rows the agent's
    program draws."
    """
    master, slave = pty.openpty()
    try:
        set_window_size(master, SCREEN_ROWS, SCREEN_COLS)
        assert screen_rows(master) == SCREEN_ROWS
    finally:
        os.close(master)
        os.close(slave)
    read_fd, write_fd = os.pipe()
    try:
        assert screen_rows(read_fd) == 0
    finally:
        os.close(read_fd)
        os.close(write_fd)
