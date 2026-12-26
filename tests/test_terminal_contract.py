# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""What the terminal receives while a step runs.

The complaint that started this: a line saying which gate had suppressed the
idle reminder appeared on the screen, at an arbitrary point in the middle of the
harness's own output, and asked for nothing. The line was diagnostic evidence
and it was being printed as news.

This pins the whole stderr contract of one real step, not just the one function
that changed. The rule is *every engine line about a running step goes to the
run's ``reminders.log``*, because a full-screen coding agent owns that terminal
and a plain line painted over its screen cannot be read or selected. Stderr
keeps the harness's own console, the step banner, the resume notice, the
attach-mode announcement, and the pty-unavailable notice. A test of one function
cannot tell whether some other writer breaks the rule.

## Does not own

The verdicts in the scripted check — :mod:`glide.nudgeexpect`. Delivery and the
audit trail — :mod:`glide.nudge`. The schedule — :mod:`glide.reminder`.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from glide import reminder as reminder_mod
from hostprobe import PTY_DENIAL, needs

# A stand-in for a coding-agent CLI. It reads its own stdin and echoes, so a
# reminder typed into it is observable. It never signals, which is the situation
# the reminder exists for.
FAKE_HARNESS = """
import sys

while True:
    line = sys.stdin.readline()
    if not line:
        break
    sys.stdout.write("got: " + line)
    sys.stdout.flush()
"""

# Long enough for the loop to run several times, short enough for a test.
DRIVE_S = 2.5


def _pump_once(
    tmp_path: Path,
    plan: dict[str, object],
    operator: bytes = b"",
    *,
    grace: float = 0.0,
    quiet_s: float | None = None,
) -> tuple[str, str]:
    """Run the real forwarding loop and return what it wrote where.

    Runs in a child process, because the two streams being compared are the
    engine's own stderr and its own stdout, and capturing either from inside the
    process under test hides what a real run would show.

    Args:
        tmp_path: The per-test temp directory, used for the child's files.
        plan: The reminder schedule to run with.
        operator: Bytes to write into the operator side of the pty first.
        grace: Seconds to wait before writing the operator bytes.
        quiet_s: The quiet interval the loop uses, in seconds. ``None`` keeps the
            production value, which is far longer than a test may run.

    Returns:
        The engine's stderr, and the run's ``reminders.log``.
    """
    root = tmp_path / "run"
    root.mkdir()
    quiet = "" if quiet_s is None else f"ptypump.QUIET_S = {quiet_s!r}"
    script = f"""
import os, pty, subprocess, sys, threading, time
from pathlib import Path
import glide.ptypump as ptypump
from glide.ptypump import State, pump
from glide import reminder as reminder_mod

root = Path({str(root)!r})
log = root / "step-task-r1.log"
log.write_text("agent is working\\n")
tui = root / "step-task-r1.tui.log"
script = root / "harness.py"
script.write_text({FAKE_HARNESS!r})

master, slave = pty.openpty()
proc = subprocess.Popen(
    [sys.executable, str(script)],
    stdin=slave, stdout=slave, stderr=slave, close_fds=True,
)
os.close(slave)
plan = {plan!r}
{quiet}
state = State(log, tui, ["STEP_DONE"], "a1b2c3d4", False, plan)
devnull = os.open(os.devnull, os.O_WRONLY)

# The engine's stderr is captured to a file, so the report the parent reads is
# this script's stdout and the two streams cannot be confused.
err_fd = os.open(root / "engine-stderr.log", os.O_WRONLY | os.O_CREAT, 0o600)
saved = os.dup(2)
os.dup2(err_fd, 2)

def drive():
    try:
        pump(proc, master, -1, devnull, state)
    except BaseException:
        pass

t = threading.Thread(target=drive, daemon=True)
t.start()
time.sleep({grace!r})
if {operator!r}:
    try:
        os.write(master, {operator!r})
    except OSError:
        pass
t.join({DRIVE_S!r})
proc.kill()
proc.wait()
os.dup2(saved, 2)
os.close(saved)
os.close(err_fd)
sidecar = root / "reminders.log"
out = sys.stdout
out.write("===STDERR===")
out.write((root / "engine-stderr.log").read_text())
out.write("===SIDECAR===")
out.write(sidecar.read_text() if sidecar.is_file() else "")
out.flush()
"""
    child = tmp_path / "drive.py"
    child.write_text(script)
    out = subprocess.run(  # noqa: S603 - argv list, no shell
        [sys.executable, str(child)],
        capture_output=True,
        text=True,
        timeout=90,
        check=False,
    )
    body = out.stdout
    stderr_part, _, sidecar_part = body.partition("===SIDECAR===")
    return stderr_part.replace("===STDERR===", ""), sidecar_part


def _plan(**overrides: object) -> dict[str, object]:
    """A schedule that fires in a second or two.

    Args:
        overrides: Keys to replace in the compressed plan.

    Returns:
        The plan to hand the loop.
    """
    return {
        **reminder_mod.default_plan(),
        "first_s": 0.3,
        "backoff": 1.0,
        "max": 1,
        "total_max": 3,
        "resubmit_s": 0.0,
        "operator_grace_s": 60.0,
        **overrides,
    }


class TestTerminalContract:
    """The screen carries decisions, not bookkeeping."""

    @needs(PTY_DENIAL)
    def test_a_suppressed_reminder_stays_off_the_terminal(self, tmp_path: Path) -> None:
        """The reported symptom, pinned end to end.

        A gate line names something the engine did not do, so it goes to the
        sidecar. This is the whole contract in one assertion, and it runs the
        real loop rather than calling decide() directly.
        """
        err, sidecar = _pump_once(tmp_path, _plan())
        assert "reminder suppressed" not in err
        assert "reminder suppressed" in sidecar

    @needs(PTY_DENIAL)
    def test_a_delivered_reminder_stays_off_the_terminal(self, tmp_path: Path) -> None:
        """A reminder the engine typed changes what the agent does next.

        Its line is evidence, so it goes to the run's ``reminders.log``. Paired with the
        assertion above on one run, this is what stops the first test from being
        satisfied by muting the engine outright.
        """
        err, sidecar = _pump_once(tmp_path, _plan(operator_grace_s=0.0))
        assert "reminder #" not in err
        assert "reminder #" in sidecar

    @needs(PTY_DENIAL)
    def test_no_engine_line_reaches_the_terminal(self, tmp_path: Path) -> None:
        """No engine line about a running step reaches the terminal.

        A full-screen coding agent owns that terminal. A plain line painted over
        its screen lands at an arbitrary point, cannot be selected with the
        mouse, and disappears only when the agent repaints, so a person reads
        it as part of the agent's own text. Every such line belongs in the run's
        ``reminders.log``.

        This runs the real loop over a real pty and captures the engine's stderr
        to a file, because a capture inside the process under test cannot show
        that a line would land on the agent's screen. The quiet interval is
        shortened so the recovery line and the delivery land in the same run,
        which is what proves the engine was not muted.
        """
        err, sidecar = _pump_once(tmp_path, _plan(operator_grace_s=0.0), quiet_s=0.3)
        assert err == ""
        assert "reminder #" in sidecar
        assert "still no completion signal" in sidecar

    def test_a_non_actionable_line_is_not_announced(self, tmp_path: Path) -> None:
        """A fixed line on the screen is noise even when it is accurate.

        The attach-mode banner printed on every step of every run, said the same
        thing each time, and asked for nothing. The mode is still reported in the
        run's result, so nothing was lost by dropping it from the screen.

        This drives the real announce function rather than the pump loop, because
        the banner is printed by ``run_attached`` *around* the loop: a test that
        only pumps would never reach it, and would pass no matter what the
        function did.
        """
        err = _announce_in_child(tmp_path, True)
        assert "attach mode" not in err

    def test_the_mode_that_costs_the_operator_is_still_announced(
        self, tmp_path: Path
    ) -> None:
        """Silencing the ordinary line must not silence the consequential one.

        Without a pty there is no console capture and no input channel, so the
        idle reminder cannot apply to that step. The operator loses a mechanism
        and is entitled to know.
        """
        err = _announce_in_child(tmp_path, False)
        assert "attach mode: plain" in err
        assert "idle reminder" in err


def _announce_in_child(tmp_path: Path, use_pty: bool) -> str:
    """Capture what the attach-mode announcement writes to a real stderr.

    Args:
        tmp_path: The per-test temp directory, used for the child script.
        use_pty: The mode to report.

    Returns:
        The captured stderr.
    """
    script = f"""
import sys
from glide.ptyrun import announce_attach_mode
announce_attach_mode({use_pty!r})
"""
    child = tmp_path / "announce.py"
    child.write_text(script)
    done = subprocess.run(  # noqa: S603 - argv list, no shell
        [sys.executable, str(child)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    return done.stderr
