# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Scripted reminder checks, over a real pty, with a fake TUI and no spend.

:mod:`glide.autoexit` proves the engine closes a session once a signal lands.
This proves the half before that: that the message is typed at all, that Enter is
re-sent when the TUI swallows it, and that each gate which is supposed to hold the
message back actually holds it.

The fake harness is a TUI stand-in that reads its own stdin and can be told to
need *n* Enters before it counts a submission. That is the point of the whole
module: a CLI which accepts the text and drops the Enter is real, upstream-closed
behaviour (opencode issue 20529), and a check that only ever sees a first Enter
succeed cannot tell whether the reminder works on such a CLI.

Each case runs the real forwarding loop on a background thread and joins with a
timeout, so a reminder that never arrives fails as a bounded failure rather than
as a hung command.

Each case also captures the engine's stderr, because what the terminal shows is
part of the behaviour under test. Every engine line about a running step goes to
the run's ``reminders.log``, while stderr keeps the harness's own console, the
step banner, the resume notice, the attach-mode announcement, and the
pty-unavailable notice. A delivered reminder must be in that file too. Both
rules are applied to every case by :meth:`Case.holds`, so a case cannot pass by
muting the engine or by leaving the capture empty.

## Does not own

The cases themselves — :mod:`glide.nudgecase`. The verdicts themselves —
:mod:`glide.nudgeexpect`. The delivery — :mod:`glide.nudge`. The schedule —
:mod:`glide.reminder`. The loop under test — :mod:`glide.ptypump`.
"""

from __future__ import annotations

import contextlib
import json
import os
import pty
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from glide.faketui import FAKE_TUI
from glide.nudgecase import MAX_ELAPSED_S, NONCE, SIGNAL, Case, cases
from glide.ptypump import State, pump
from glide.ptysession import console_path, enter_raw, leave_raw


def _audit_lines(root: Path) -> list[str]:
    """Read a case's reminder audit lines.

    Args:
        root: The case's scratch directory.

    Returns:
        The audit lines, or an empty list when there are none.
    """
    sidecar = root / "reminders.log"
    if not sidecar.is_file():
        return []
    return [line.strip() for line in sidecar.read_text().splitlines() if line.strip()]


def _engine_stderr(root: Path) -> str:
    """Read what the engine wrote to the stream the operator sees.

    Args:
        root: The case's scratch directory.

    Returns:
        The captured stderr, or an empty string when there is none.
    """
    capture = root / "engine-stderr.log"
    if not capture.is_file():
        return ""
    with contextlib.suppress(OSError):
        return capture.read_text()
    return ""


def _teardown(
    proc: subprocess.Popen[bytes],
    child_master: int,
    op_master: int,
    op_slave: int,
    null_fd: int,
    attrs: Any,
) -> None:
    """Tear down one case's child, descriptors, and terminal mode.

    Args:
        proc: The fake TUI process.
        child_master: The child's pty master.
        op_master: The writable end of the operator pty.
        op_slave: The loop's read end of the operator pty.
        null_fd: The descriptor console output is discarded through.
        attrs: The saved terminal attributes, for restoration.
    """
    with contextlib.suppress(Exception):
        proc.kill()
        proc.wait(timeout=5)
    with contextlib.suppress(Exception):
        leave_raw(op_slave, attrs)
    for fd in (child_master, op_master, op_slave, null_fd):
        with contextlib.suppress(OSError):
            os.close(fd)


def run_case(case: Case, root: Path) -> dict[str, Any]:
    """Run one case against the real forwarding loop.

    Args:
        case: The case to run.
        root: A scratch directory for this case.

    Returns:
        What was observed: whether it held, how long it took, what was typed, and
        the audit trail.
    """
    log = root / "step-task-r1.log"
    seen = root / "seen.txt"
    script = root / "fake_tui.py"
    log.write_text("")
    script.write_text(FAKE_TUI)
    argv = [
        sys.executable,
        str(script),
        str(log),
        str(seen),
        str(case.need),
        case.banner,
        SIGNAL,
        NONCE,
        "1" if case.frame else "",
    ]
    child_master, child_slave = pty.openpty()
    op_master, op_slave = pty.openpty()
    null_fd = os.open(os.devnull, os.O_WRONLY)
    # The engine's stderr is the stream the operator sees, so a case has to read
    # it to say anything about what the operator is shown. It is captured to a
    # file rather than inherited: this process also prints the JSON result, and
    # the two must not be confused for one another.
    engine_err = os.open(root / "engine-stderr.log", os.O_WRONLY | os.O_CREAT, 0o600)
    saved_stderr = os.dup(2)
    os.dup2(engine_err, 2)
    attrs = enter_raw(op_slave)
    proc = subprocess.Popen(  # noqa: S603 - argv list, no shell
        argv,
        stdin=child_slave,
        stdout=child_slave,
        stderr=child_slave,
        close_fds=True,
    )
    os.close(child_slave)
    state = State(log, console_path(log), [SIGNAL], NONCE, False, case.plan)
    started = time.time()
    failures: list[str] = []

    def drive() -> None:
        try:
            with console_path(log).open("wb") as capture:
                state.capture = capture
                pump(
                    proc,
                    child_master,
                    op_slave,
                    null_fd,
                    state,
                )
        except BaseException as err:  # noqa: BLE001 - reported, not raised
            failures.append(f"{type(err).__name__}: {err}")

    worker = threading.Thread(target=drive, daemon=True)
    worker.start()
    if case.operator:
        time.sleep(0.2)
        with contextlib.suppress(OSError):
            os.write(op_master, case.operator)
    # Stop as soon as the fake TUI has recorded a submission, so a passing case
    # costs a second or two rather than the full budget. A case that expects
    # nothing to be typed never satisfies this and runs the whole budget, which is
    # the point: "nothing arrived" is only evidence after waiting.
    deadline = started + case.wait_s
    while time.time() < deadline and worker.is_alive():
        if seen.exists():
            break
        time.sleep(0.1)
    time.sleep(0.3)
    elapsed = round(time.time() - started, 2)
    still_running = worker.is_alive()
    _teardown(proc, child_master, op_master, op_slave, null_fd, attrs)
    worker.join(5)
    # Only now that the loop has stopped writing is the capture safe to read, and
    # only now is it safe to give this process its own stderr back.
    os.dup2(saved_stderr, 2)
    os.close(saved_stderr)
    os.close(engine_err)
    result: dict[str, Any] = {
        "case": case.name,
        "elapsed_s": elapsed,
        "loop_open_at_teardown": still_running,
        "typed": seen.read_text().strip() if seen.exists() else "",
        "audit": _audit_lines(root),
        "stderr": _engine_stderr(root),
        "error": failures[0] if failures else "",
    }
    result["ok"] = not failures and case.holds(result)
    return result


def run_nudgecheck() -> int:
    """Run every scripted reminder case.

    Returns:
        ``0`` when every case held, ``1`` otherwise.
    """
    results: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="glide-nudgecheck-") as tmp:
        root = Path(tmp)
        for index, case in enumerate(cases()):
            case_root = root / f"case{index}"
            case_root.mkdir()
            results.append(run_case(case, case_root))
    ok = all(bool(item["ok"]) for item in results)
    print(
        json.dumps({"nudgecheck": "pass" if ok else "fail", "cases": results}, indent=2)
    )
    return 0 if ok else 1


__all__ = [
    "MAX_ELAPSED_S",
    "NONCE",
    "SIGNAL",
    "Case",
    "run_case",
    "run_nudgecheck",
]
