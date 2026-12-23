# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Terminal and pty plumbing for an attached harness session.

Everything here is about getting a full-screen TUI to run attached to the
operator's own terminal while the engine can also see what it prints. That means
a pty, the operator's terminal size and modes mirrored into it, and a clean
teardown.

**The harness must own the terminal it is given.** The pty is not merely the
child's stdin and stdout: the child takes it as its *controlling* terminal. A pty
no session owns has no foreground process group, and a window-size change is
delivered only to that group — so a harness put on an unowned pty starts at the
right size and then never reflows when the operator resizes, which is the whole
"my TUI will not resize" failure. ``setsid()`` on its own does not do this; it
leaves the child a session leader that owns nothing, which is exactly the state
``TIOCSCTTY`` is waiting for.

The pty is a **fallback, never a retry**. Setup failures raise
:class:`PtyUnavailable` so the caller may spawn plainly instead, because nothing
has run yet. Any failure *after* the child started must fail the step instead: a
second run of the same harness would double-spend and race on the run directory.
"""

from __future__ import annotations

import contextlib
import os
import select
import signal as signal_mod
import struct
import subprocess
import sys
from pathlib import Path
from typing import Any, cast

from glide.errors import Fail
from glide.nofollow import nofollow
from glide.procgroup import KILL_SIGNAL, descendants, send

try:  # pragma: no cover - platform dependent, not exercised by the suite
    import fcntl
    import pty
    import termios
    import tty
except ImportError:  # pragma: no cover - non-POSIX platforms
    fcntl = pty = termios = tty = cast("Any", None)

# Whether the pty modules above are the real ones. Every entry point that needs
# them checks this first, so a platform without them falls back to a plain spawn.
HAVE_PTY = pty is not None

# How long to wait for a child that has already been signalled to exit.
REAP_TIMEOUT_S = 5

# How many times to drain the pty after the child exits, to catch output written
# just before it went away.
DRAIN_ROUNDS = 20

_READ_SIZE = 65536


class PtyUnavailable(Exception):
    """The pty could not be set up, so a plain spawn is a safe fallback.

    Raised only *before* a child is spawned.
    """


def set_winsize(master: int, stdin_fd: int) -> None:
    """Mirror the operator's terminal size into the pty, best-effort.

    Args:
        master: The pty master descriptor.
        stdin_fd: The operator's stdin descriptor.
    """
    if not HAVE_PTY:
        return
    try:
        size = fcntl.ioctl(stdin_fd, termios.TIOCGWINSZ, b"\0" * 8)
    except OSError:
        return
    with contextlib.suppress(OSError):
        fcntl.ioctl(master, termios.TIOCSWINSZ, size)


def screen_rows(master: int) -> int:
    """The number of rows in the pty's window, or ``0`` when it is unknown.

    The window is the terminal the engine is attached to, copied into the pty by
    :func:`set_winsize`, so it is how many rows the agent's program draws. The
    engine reads it so a screen is a screen and not a guess.

    Args:
        master: The pty master descriptor.

    Returns:
        The row count, or ``0`` when the window size cannot be read.
    """
    if not HAVE_PTY:
        return 0
    try:
        size = fcntl.ioctl(master, termios.TIOCGWINSZ, b"\0" * 8)
    except OSError:
        return 0
    return int(struct.unpack("HHHH", size)[0])


def _take_controlling_terminal() -> None:
    """Make the child's own pty its controlling terminal, from inside the child.

    Runs between ``fork()`` and ``exec``, after ``setsid()``: the child is then a
    session leader with no controlling terminal, which is precisely what
    ``TIOCSCTTY`` requires. Without it the harness holds a terminal it does not
    own, and ``TIOCSWINSZ`` has nobody to notify — the size changes and the TUI
    it is attached to never hears about it.

    A failure here raises in the child before the harness has run anything, and
    reaches the parent as an ``OSError`` from ``Popen``, which is the
    :class:`PtyUnavailable` path that lets the caller spawn plainly instead.
    """
    if not HAVE_PTY:
        return
    fcntl.ioctl(0, termios.TIOCSCTTY, 0)


def spawn(
    cmd: list[str],
    cwd: str | None,
    env: dict[str, str] | None,
    stdin_fd: int,
) -> tuple[subprocess.Popen[bytes], int]:
    """Open a pty and spawn a harness into it.

    Args:
        cmd: The command to spawn.
        cwd: The working directory for the child.
        env: The child's environment, or ``None`` to inherit.
        stdin_fd: The operator's stdin, used to copy the terminal size.

    Returns:
        The running child and the pty master descriptor. The caller owns closing
        the master.

    Raises:
        PtyUnavailable: The pty or the spawn could not be set up. Nothing has
            run yet, so a plain spawn is a safe fallback.
        Fail: The binary does not exist. This is a config error, not a fallback
            case: a plain retry would fail identically, and reporting it as a
            fallback would hide a missing CLI behind a confusing success.
    """
    try:
        master, slave = pty.openpty()
    except OSError as err:
        raise PtyUnavailable(f"openpty failed: {err}") from err
    set_winsize(master, stdin_fd)
    try:
        proc = subprocess.Popen(  # noqa: S603 - argv list, never a shell string
            cmd,
            stdin=slave,
            stdout=slave,
            stderr=slave,
            cwd=cwd,
            env=env,
            # Its own session, so a Ctrl-C aimed at the operator's process group
            # is handled by the engine rather than racing the child, and then the
            # pty it was handed becomes that session's controlling terminal. The
            # second half is load-bearing: a resize is reported to the terminal's
            # foreground process group, so a harness that does not own its pty
            # never learns the window changed.
            start_new_session=True,
            preexec_fn=_take_controlling_terminal,
        )
    except FileNotFoundError as err:
        os.close(master)
        os.close(slave)
        raise Fail(f"harness binary missing ({cmd[0]} not on PATH)") from err
    except OSError as err:
        os.close(master)
        os.close(slave)
        raise PtyUnavailable(f"spawn failed: {err}") from err
    os.close(slave)
    return proc, master


def drain(master: int, out_fd: int, tui_path: Path) -> None:
    """Echo and capture whatever the child wrote just before exiting.

    Args:
        master: The pty master descriptor.
        out_fd: Where the console is echoed.
        tui_path: The console capture file.
    """
    for _ in range(DRAIN_ROUNDS):
        try:
            ready, _, _ = select.select([master], [], [], 0)
        except (OSError, ValueError):
            return
        if master not in ready:
            return
        try:
            chunk = os.read(master, _READ_SIZE)
        except OSError:
            return
        if not chunk:
            return
        with contextlib.suppress(OSError):
            os.write(out_fd, chunk)
        with (
            contextlib.suppress(OSError),
            open(tui_path, "ab", opener=nofollow) as handle,
        ):
            handle.write(chunk)


def reap(proc: subprocess.Popen[bytes]) -> int:
    """Wait for the child, killing it if it lingers.

    Args:
        proc: The running child.

    Returns:
        The child's return code.
    """
    returncode = proc.poll()
    if returncode is None:
        try:
            returncode = proc.wait(timeout=REAP_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            send(proc, KILL_SIGNAL, descendants(proc.pid))
            returncode = proc.wait(timeout=REAP_TIMEOUT_S)
    return int(returncode)


def enter_raw(stdin_fd: int) -> Any:
    """Put the operator's terminal into raw mode, if it was a terminal at all.

    Args:
        stdin_fd: The operator's stdin descriptor.

    Returns:
        The original attributes, or ``None`` when stdin was not a terminal. The
        caller passes the result back to :func:`leave_raw` unconditionally.
    """
    if not HAVE_PTY:
        return None
    try:
        attrs = termios.tcgetattr(stdin_fd)
    except termios.error:
        return None
    tty.setraw(stdin_fd)
    return attrs


def leave_raw(stdin_fd: int, attrs: Any) -> None:
    """Restore the operator's terminal attributes.

    Args:
        stdin_fd: The operator's stdin descriptor.
        attrs: What :func:`enter_raw` returned, or ``None``.
    """
    if attrs is None:
        return
    with contextlib.suppress(termios.error, OSError):
        termios.tcsetattr(stdin_fd, termios.TCSADRAIN, attrs)


def install_winch(master: int, stdin_fd: int) -> Any:
    """Follow terminal resizes so the pty tracks the operator's window.

    Args:
        master: The pty master descriptor.
        stdin_fd: The operator's stdin descriptor.

    Returns:
        The previous handler, or ``None`` when it could not be installed.
    """

    def _on_winch(_signum: int, _frame: Any) -> None:
        set_winsize(master, stdin_fd)

    try:
        return signal_mod.signal(signal_mod.SIGWINCH, _on_winch)
    except (ValueError, OSError):
        return None


def restore_winch(previous: Any) -> None:
    """Put the previous SIGWINCH handler back.

    Args:
        previous: What :func:`install_winch` returned, or ``None``.
    """
    if previous is None:
        return
    with contextlib.suppress(ValueError, OSError):
        signal_mod.signal(signal_mod.SIGWINCH, previous)


def console_path(log_path: Path) -> Path:
    """Return the console capture path beside a run log.

    Args:
        log_path: The step's run log.

    Returns:
        The capture path. The ``.tui.log`` suffix is what every log scan excludes
        when it looks for "the" run log, so a mirror can never be mistaken for it.
    """
    return log_path.with_name(log_path.stem + ".tui.log")


def stdin_fd() -> int:
    """Return the operator's stdin descriptor.

    Returns:
        The descriptor number.
    """
    return sys.stdin.fileno()


__all__ = [
    "DRAIN_ROUNDS",
    "HAVE_PTY",
    "REAP_TIMEOUT_S",
    "PtyUnavailable",
    "console_path",
    "drain",
    "enter_raw",
    "install_winch",
    "leave_raw",
    "reap",
    "restore_winch",
    "screen_rows",
    "set_winsize",
    "spawn",
    "stdin_fd",
]
