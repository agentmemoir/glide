# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Tests for the attached session: auto-exit and the idle reminder.

Source: ``glide/attach.py``, ``glide/reminder.py``, ``glide/quiet.py``, and
``glide/runlog.py``.

Everything here is pure scheduling, which is why it can be tested at all: the
dangerous parts of this subsystem are *timing* decisions, and a timing decision
with no pure function behind it is a timing decision nobody can check.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from glide.attach import (
    GRACE_S,
    IDLE_NUDGE_S,
    POLL_S,
    STABLE_POLLS,
    poll_stable,
    wanted_signal,
)
from glide.errors import Fail
from glide.ptypump import read_state
from glide.quiet import QUIET_S, nudge_log
from glide.reminder import (
    IDLE_REMIND_BACKOFF,
    IDLE_REMIND_MAX,
    IDLE_REMIND_S,
    default_plan,
    reminder_due,
)
from glide.runlog import (
    MIRROR_SUFFIX,
    latest_run_log,
    log_text,
    read_log,
    run_logs,
)
from glide.signals import log_done

NONCE = "a1b2c3d4"


class TestAutoExitStability:
    """Growth resets the counter; only a quiet signal accumulates it."""

    def test_growth_resets_to_zero(self) -> None:
        """A signal followed by more work must not close the session.

        Source: attach.py, "Without that gate, a signal echoed mid-run followed by
        more work would close the session on an agent that was still busy."
        """
        assert poll_stable(True, True, 5) == 0

    def test_a_quiet_signal_accumulates(self) -> None:
        """Two quiet polls showing a signal is the close condition."""
        assert poll_stable(True, False, 1) == 2

    def test_quiet_without_a_signal_stays_zero(self) -> None:
        """Silence is not completion."""
        assert poll_stable(False, False, 3) == 0

    def test_a_quiet_non_signal_resets(self) -> None:
        """Losing the signal mid-wait must reset, not leave a stale count."""
        assert poll_stable(False, False, 2) == 0

    def test_the_close_needs_consecutive_quiet_polls(self) -> None:
        """One poll is not enough; a single sample is not stability.

        Source: attach.py, "A stable counter accumulates only while the log shows a
        signal *and* nothing is growing."
        """
        assert STABLE_POLLS >= 2
        assert poll_stable(True, False, 0) < STABLE_POLLS

    def test_the_grace_window_is_long_enough_to_read(self) -> None:
        """The session is closed so the operator can read the on-screen summary.

        Source: attach.py, "wait ``GRACE_S`` so the operator can read the on-screen
        summary before the session closes underneath them."
        """
        assert GRACE_S >= 5.0

    def test_the_poll_is_frequent_enough_to_be_responsive(self) -> None:
        """A coarse poll makes the grace window feel like an extra delay."""
        assert POLL_S <= 2.0


class TestWantedSignal:
    """How the engine describes what it is waiting for."""

    def test_a_routing_step_names_its_signals(self) -> None:
        """The operator needs the exact word to type."""
        assert wanted_signal(["A_DONE", "A_BLOCKED"], None) == "one of A_DONE/A_BLOCKED"

    def test_an_end_step_names_the_token_shapes(self) -> None:
        """An end step has no keys, so the token shapes are what it can say."""
        text = wanted_signal(None, None)
        assert "*_DONE" in text and "*_APPROVED" in text and "*_REJECTED" in text

    def test_the_nonce_is_named_when_there_is_one(self) -> None:
        """Without the token in the message, the operator cannot reproduce it."""
        assert NONCE in wanted_signal(["A_DONE"], NONCE)

    def test_no_nonce_means_no_token_in_the_message(self) -> None:
        """A step with no nonce must not be told to supply one."""
        assert NONCE not in wanted_signal(["A_DONE"], None)


class TestNudge:
    """The recovery line an operator gets when a step goes quiet."""

    def test_the_line_carries_the_exact_command(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """An operator who must reconstruct the quoting will get it wrong.

        Source: quiet.py, "The line carries the **exact** command to run, not a
        description of it."
        """
        log = tmp_path / "s-task-r1.log"
        log.write_text("working\n")
        nudge_log(log, "one of A_DONE", NONCE)
        out = (tmp_path / "reminders.log").read_text()
        assert "printf" in out
        assert f"{NONCE}" in out
        assert str(log) in out
        assert capsys.readouterr().err == ""

    def test_the_absence_of_a_nonce_shows_no_empty_token(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """A blank token in the command would be typed literally by the operator.

        Checked on the signal argument itself: the space between ``printf``'s own
        two arguments is legitimate, so the assertion is that the *signal* carries
        no trailing separator.
        """
        nudge_log(tmp_path / "s.log", "one of A_DONE", None)
        line = (tmp_path / "reminders.log").read_text()
        assert "'<SIGNAL>' >>" in line
        assert "'<SIGNAL> '" not in line

    def test_a_nonce_is_appended_to_the_signal(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """With a nonce the command names the exact token to write."""
        nudge_log(tmp_path / "s.log", "one of A_DONE", NONCE)
        assert f"'<SIGNAL> {NONCE}'" in (tmp_path / "reminders.log").read_text()


class TestReminderSchedule:
    """When a reminder is due. Pure, so every branch is checkable."""

    def test_due_after_the_first_interval(self) -> None:
        """Not before the quiet interval, and then yes."""
        plan = default_plan()
        assert not reminder_due(plan["first_s"] - 1, 0.0, 0, 0.0, plan)
        assert reminder_due(plan["first_s"], 0.0, 0, 0.0, plan)

    def test_repeats_back_off(self) -> None:
        """Each later reminder is twice as far out.

        Source: reminder.py, "a first nudge after the quiet interval, each later one
        twice as far out, at most three per invocation".
        """
        plan = default_plan()
        second = plan["first_s"] * plan["backoff"]
        assert not reminder_due(second - 1, 0.0, 1, 0.0, plan)
        assert reminder_due(second, 0.0, 1, 0.0, plan)

    def test_the_budget_caps(self) -> None:
        """Without a cap, a long silence would type at an agent forever."""
        plan = default_plan()
        assert not reminder_due(1e9, 0.0, IDLE_REMIND_MAX, 0.0, plan)

    def test_a_disabled_plan_stays_silent(self) -> None:
        """A CLI that might prompt the operator is never nudged."""
        plan = {**default_plan(), "enabled": False}
        assert not reminder_due(1e9, 0.0, 0, 0.0, plan)

    def test_an_unstarted_agent_stays_silent(self) -> None:
        """There is no input channel to type into yet."""
        assert not reminder_due(1e9, 0.0, 0, 0.0, default_plan(), started=False)

    def test_recent_operator_typing_suppresses_it(self) -> None:
        """A human who just typed owns the input box, so nothing is typed yet.

        Source: reminder.py, "a half-typed human message is never submitted by the
        reminder's own Enter".
        """
        plan = default_plan()
        typed = 1e6
        inside = typed + plan["operator_grace_s"] - 1
        assert not reminder_due(inside, 0.0, 0, typed, plan)

    def test_the_operator_hold_expires(self) -> None:
        """A keypress silences the reminder briefly, not for the whole run.

        This is the failure the grace window exists for: a keypress during a
        long run used to suppress every later reminder, so a finished-but-silent
        agent stayed silent and the run looked stuck.

        Source: reminder.py, "the wait is bounded on purpose: a keypress during a
        multi-hour run used to silence the reminder for the rest of that run".
        """
        plan = default_plan()
        typed = 1e6
        after = typed + plan["operator_grace_s"]
        assert reminder_due(after, 0.0, 0, typed, plan)

    def test_the_production_schedule_is_the_documented_one(self) -> None:
        """The constants in the module docstring and the schedule must agree."""
        plan = default_plan()
        assert plan["first_s"] == IDLE_REMIND_S == 300.0
        assert plan["backoff"] == IDLE_REMIND_BACKOFF == 2.0
        assert plan["max"] == IDLE_REMIND_MAX == 3

    def test_a_compressed_schedule_does_not_mutate_the_default(self) -> None:
        """A test compressing the schedule must not change anyone else's."""
        plan = default_plan()
        plan["first_s"] = 0.1
        assert default_plan()["first_s"] == IDLE_REMIND_S


class TestRunLogSelection:
    """The run log is the record; the console capture is not."""

    def test_the_mirror_is_excluded(self, tmp_path: Path) -> None:
        """Appending to a ``.tui.log`` would write the signal where nothing reads it.

        Source: runlog.py, "**The run log is the record; the console capture is
        not.**" A recovery appending to the mirror would leave the step unrouted
        with no obvious cause.
        """
        (tmp_path / "s-task-r1.log").write_text("real")
        (tmp_path / "s-task-r1.tui.log").write_text("mirror")
        assert run_logs(tmp_path, "s") == [tmp_path / "s-task-r1.log"]
        assert latest_run_log(tmp_path, "s") == tmp_path / "s-task-r1.log"

    def test_the_latest_attempt_wins(self, tmp_path: Path) -> None:
        """A retry's log is the current one."""
        for visit in (1, 2, 10):
            (tmp_path / f"s-task-r{visit}.log").write_text("x")
        latest = latest_run_log(tmp_path, "s")
        assert latest is not None
        assert latest.name == "s-task-r10.log"

    def test_no_logs_returns_none(self, tmp_path: Path) -> None:
        """A step that never ran has no log."""
        assert latest_run_log(tmp_path, "s") is None

    def test_the_mirror_suffix_is_what_marks_it(self) -> None:
        """One convention, used by every search for the run log."""
        assert MIRROR_SUFFIX == ".tui.log"

    def test_an_empty_log_is_refused(self, tmp_path: Path) -> None:
        """Routing on an empty log would advance with no evidence the work happened.

        Source: runlog.py, "An empty log is a failure, not an empty output."
        """
        path = tmp_path / "s-task-r1.log"
        path.write_text("  \n\n")
        with pytest.raises(Fail, match="run log empty"):
            read_log(path)

    def test_the_quiet_window_matches_both_paths(self) -> None:
        """The pty path and the plain path must nudge on the same schedule.

        A divergence here would mean the recovery line appears at a different time
        depending on how the operator launched the run.
        """
        assert QUIET_S == IDLE_NUDGE_S


# A lone continuation byte, the shape a harness leaves when one byte of a
# multi-byte character is written on its own.
STRAY_BYTE = b"\x82"


class TestUndecodableLogBytes:
    """A run log is agent-written, so it is untrusted input.

    The failure these pin: a harness wrote one undecodable byte into its run log,
    the forwarding loop's strict decode raised ``UnicodeDecodeError`` out of
    ``pump``, and the engine exited non-zero. The driver read that as the phase
    stopping, wrote a halt marker, and the pipeline sat refusing to advance for
    hours over a single byte in a file the agent cannot edit.
    """

    def test_a_stray_byte_does_not_raise(self) -> None:
        """The decode must not raise; that raise is what killed the run."""
        assert log_text(b"note: " + STRAY_BYTE + b"tail") == "note: \ufffdtail"

    def test_the_signal_still_routes(self, tmp_path: Path) -> None:
        """A byte earlier in the log must not cost the step its completion."""
        path = tmp_path / "s-task-r1.log"
        path.write_bytes(b"progress " + STRAY_BYTE + b"\nDEVELOPER_DONE a1b2c3d4\n")
        assert log_done(read_log(path), ["DEVELOPER_DONE"], "a1b2c3d4")

    def test_a_mangled_byte_cannot_invent_a_completion(self, tmp_path: Path) -> None:
        """Replacement must not route the pipeline on a signal nobody wrote.

        The signal grammar matches bare ASCII tokens and the replacement
        character is not one, so a mangled byte can only hide a signal, never
        create one.
        """
        path = tmp_path / "s-task-r1.log"
        path.write_bytes(b"still working" + STRAY_BYTE + b"\n")
        assert not log_done(read_log(path), ["DEVELOPER_DONE"], "a1b2c3d4")

    def test_the_poll_loop_survives_a_stray_byte(self, tmp_path: Path) -> None:
        """The forwarding loop's read must survive what a harness can write.

        Source: runlog.py, "a strict decode would kill the run over one stray byte
        in a file the agent cannot edit."
        """
        path = tmp_path / "s-task-r1.log"
        path.write_bytes(b"working" + STRAY_BYTE + b"\n")
        text, size = read_state(path)
        assert text.endswith("\n")
        assert size == path.stat().st_size

    def test_the_size_describes_the_bytes_that_were_decoded(
        self, tmp_path: Path
    ) -> None:
        """A size and a text must never describe different moments.

        Growth detection compares the size across polls, so a size taken from a
        second stat of a log still being appended to can describe bytes the text
        never saw. The size must come from the same read.
        """
        path = tmp_path / "s-task-r1.log"
        path.write_bytes(b"one\n")
        _, first = read_state(path)
        path.write_bytes(b"one\ntwo\n")
        _, second = read_state(path)
        assert first < second

    def test_a_missing_log_is_still_reported_as_missing(self, tmp_path: Path) -> None:
        """Tolerance for bad bytes must not hide an absent log."""
        assert read_state(tmp_path / "absent.log") == ("", -1)
