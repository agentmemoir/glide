# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The top-level attach call: run a harness and wait for its signal.

Under a terminal the child runs under a pty, so the operator sees an identical
interface while the engine also captures the console to
``<step>-task-r<N>.tui.log`` and scans it with the same signal predicate. Without
a terminal — or when the pty cannot be set up — it falls back to a plain attached
spawn with inherited stdio: no console capture, and therefore no agent input
channel, so the idle reminder does not apply there and only the stderr warning
does.

The plain spawn is a fallback only for pty *setup* failure. If the pty child
already started, a failure fails the step instead of re-spawning: a double run
would double-spend and race on the run directory.
"""

from __future__ import annotations

import contextlib
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from glide.attach import (
    KillStep,
    restore_terminal,
    run_plain,
    terminate,
)
from glide.errors import Fail
from glide.nofollow import nofollow
from glide.ptypump import State, pump
from glide.ptysession import (
    HAVE_PTY,
    PtyUnavailable,
    console_path,
    drain,
    enter_raw,
    install_winch,
    leave_raw,
    reap,
    restore_winch,
    spawn,
    stdin_fd,
)
from glide.runlog import mirror_signal, read_log

# The attach modes, reported in the run's result. The mode that costs the
# operator something is also announced on stderr, because it changes what the
# engine can do; the ordinary one is not.
MODE_PTY = "pty"
MODE_PLAIN = "plain"


def announce_attach_mode(use_pty: bool) -> None:
    """Say on stderr only when the attach mode costs the operator something.

    Without a pty there is no console capture and no input channel, so the idle
    reminder cannot apply to that step at all. That is worth saying out loud. With
    a pty it is the ordinary case: the line said the same thing on every step of
    every run, never changed, and asked for nothing, so it was noise on a
    terminal shared with the agent's own output. The mode is in the run's JSON
    result either way, and the step banner already names the live step.

    Split out so the choice is testable without a terminal, which is the only
    thing that makes it testable at all.

    Args:
        use_pty: Whether the pty path will be taken.
    """
    if use_pty:
        return
    print(
        "glide: attach mode: plain (no console capture, so the idle reminder "
        "does not apply to this step)",
        file=sys.stderr,
        flush=True,
    )


def echo_target(out_fd: int | None) -> int:
    """Return the descriptor the harness console is echoed to.

    The console is operator prose, so it belongs on stderr with every other line
    the engine says, and stdout stays one machine-readable payload. The choice is
    visible only while a terminal is attached, because without one there is no
    console capture to echo.

    Args:
        out_fd: An explicit descriptor, or ``None`` for the default.

    Returns:
        The descriptor to echo the harness console to.
    """
    return sys.stderr.fileno() if out_fd is None else out_fd


def run_attached(
    cmd: list[str],
    log_path: Path,
    when: list[str] | None,
    nonce: str | None,
    *,
    cwd: str | None = None,
    env: dict[str, str] | None = None,
    autosubmit: bool = False,
    reminder: dict[str, Any] | None = None,
    out_fd: int | None = None,
) -> tuple[str, int, dict[str, Any]]:
    """Run a harness attached in the foreground and wait for its signal.

    Args:
        cmd: The command to spawn.
        log_path: The step's run log.
        when: The step's routing map keys, or ``None`` for an end step.
        nonce: The per-invocation token, or ``None``.
        cwd: The working directory for the child.
        env: The child's environment, or ``None`` to inherit.
        autosubmit: Press Enter until the stage starts.
        reminder: Schedule override, for tests.
        out_fd: Where the console is echoed, defaulting to stderr.

    Returns:
        The log text, the child's return code, and an info mapping carrying the
        attach mode, the capture path, and any console-only signal.

    Raises:
        KeyboardInterrupt: The operator pressed Ctrl-C. The resume state written
            before the invocation is what lets the same command continue.
        Fail: The binary is missing, the agent never wrote a usable run log, or
            something failed after the pty child started.
    """
    use_pty = HAVE_PTY and sys.stdin.isatty() and sys.stdout.isatty()
    announce_attach_mode(use_pty)
    try:
        if use_pty:
            try:
                text, code, info = _run_pty(
                    cmd,
                    log_path,
                    when,
                    nonce,
                    cwd,
                    env,
                    autosubmit,
                    reminder,
                    out_fd,
                )
                info["attach"] = MODE_PTY
                return text, code, info
            except PtyUnavailable as err:
                print(
                    f"glide: pty unavailable ({err}); plain spawn",
                    file=sys.stderr,
                    flush=True,
                )
        text, code, info = run_plain(cmd, log_path, when, nonce, cwd, env)
        info["attach"] = MODE_PLAIN
        return text, code, info
    finally:
        restore_terminal()


def _run_pty(
    cmd: list[str],
    log_path: Path,
    when: list[str] | None,
    nonce: str | None,
    cwd: str | None,
    env: dict[str, str] | None,
    autosubmit: bool,
    reminder: dict[str, Any] | None,
    out_fd: int | None,
) -> tuple[str, int, dict[str, Any]]:
    """Run one harness under a pty and capture its console.

    Args:
        cmd: The command to spawn.
        log_path: The step's run log.
        when: The step's routing map keys, or ``None`` for an end step.
        nonce: The per-invocation token, or ``None``.
        cwd: The working directory for the child.
        env: The child's environment, or ``None`` to inherit.
        autosubmit: Press Enter until the stage starts.
        reminder: Schedule override, for tests.
        out_fd: Where the console is echoed, defaulting to stderr.

    Returns:
        The log text, the child's return code, and an info mapping.

    Raises:
        PtyUnavailable: Setup failed before the child started; a plain spawn is
            still safe.
        Fail: The console capture cannot be opened, or something failed after the
            child started, which fails the step.
        KeyboardInterrupt: The operator pressed Ctrl-C.
    """
    operator_stdin = stdin_fd()
    tui_path = console_path(log_path)
    # Opened before the child starts, so a capture that cannot be written stops the
    # step and never a running agent.
    try:
        capture_fd = nofollow(str(tui_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC)
    except OSError as err:
        raise Fail(f"cannot open the console capture {tui_path} ({err})") from err
    with os.fdopen(capture_fd, "wb") as capture:
        proc, master = spawn(cmd, cwd, env, operator_stdin)
        state = State(log_path, tui_path, when, nonce, autosubmit, reminder)
        state.capture = capture
        echo_to = echo_target(out_fd)
        attrs = enter_raw(operator_stdin)
        previous_winch = install_winch(master, operator_stdin)
        try:
            pump(proc, master, operator_stdin, echo_to, state)
        except KillStep:
            _terminate_and_close(proc, master)
            raise KeyboardInterrupt from None
        except BaseException:
            # Never leave a half-driven child behind, whatever went wrong.
            _terminate_and_close(proc, master)
            raise
        finally:
            leave_raw(operator_stdin, attrs)
            restore_winch(previous_winch)
    drain(master, echo_to, tui_path)
    with contextlib.suppress(OSError):
        os.close(master)
    code = reap(proc)
    text = read_log(log_path)
    return (
        text,
        code,
        {
            "tui_log": str(tui_path),
            "mirror_signal": mirror_signal(text, tui_path, when, nonce),
        },
    )


def _terminate_and_close(proc: subprocess.Popen[bytes], master: int) -> None:
    """Tear down a started pty child and its master descriptor.

    Args:
        proc: The running child.
        master: The pty master descriptor.
    """
    terminate(proc)
    with contextlib.suppress(OSError):
        os.close(master)


__all__ = [
    "MODE_PLAIN",
    "MODE_PTY",
    "KillStep",
    "PtyUnavailable",
    "announce_attach_mode",
    "run_attached",
]
