# Copyright 2026 Agent Memoir Developers (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Tests for the reminder's gates and the evidence it leaves behind.

``test_reminder_safety.py`` covers what the text is allowed to say. This file
covers the decisions around it: which gate stopped a reminder, what the audit
records, and the liveness marker a host watchdog is meant to read.

The reasoning these pin is not cosmetic. A silent screen is what a finished agent
and a mid-thought agent both look like — opencode issue 25094 documents a thinking
block with no output and no progress indicator — so every gate here exists to
avoid typing "you may be finished" into an agent that is still working, and every
suppression is recorded so the next occurrence is diagnosable without reading
code.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import pytest

from glide.nudge import (
    ACTIVITY_NAME,
    decide,
    looks_busy,
    record,
    report,
    touch_activity,
)
from glide.quiet import LIVENESS_HINT, nudge_stderr
from glide.reminder import (
    IDLE_REMIND_TOTAL_MAX,
    default_plan,
    reminder_decision,
    reminder_due,
)

NOW = 10_000.0

# The positional arguments of ``reminder_decision``, in declaration order. Rows
# are shorter than the full parameter list wherever the trailing optionals keep
# their defaults, which is why this is a union rather than one tuple type.
GateArgs = (
    tuple[float, float, int, float, dict[str, Any]]
    | tuple[float, float, int, float, dict[str, Any], bool, int]
)


class TestBusyTail:
    """A console still showing turn markers belongs to a working agent."""

    @pytest.mark.parametrize(
        "tail",
        [
            "working (esc to interrupt)",
            "esc to interrupt",
            "Thinking...",
            "streaming response",
            "tool call: bash",
            "Reading src/main.rs",
        ],
    )
    def test_turn_markers_are_busy(self, tail: str) -> None:
        """The markers a TUI shows mid-turn are recognised.

        Source: nudge.py, "A false non-match types a completion-shaped instruction
        into a live turn, which can make an unfinished step look finished, so the
        pattern leans towards matching."
        """
        assert looks_busy(tail)

    @pytest.mark.parametrize(
        "tail",
        [
            "all 12 tests passed",
            "wrote findings.json",
            "task complete",
            "cleaned up, exiting",
            "",
        ],
    )
    def test_finished_output_is_not_busy(self, tail: str) -> None:
        """The opposite error is worse than a late reminder, but a pattern that
        matched ordinary prose would disable the reminder permanently."""
        assert not looks_busy(tail)

    def test_only_a_recent_window_is_examined(self) -> None:
        """A turn marker scrolled well up is history, not the current state.

        The window is the last three lines, so a marker one or two lines back still
        counts — a TUI redraws in place, and the marker may be the line just
        overwritten. A marker far up does not.
        """
        assert looks_busy("tool call: bash\nreading x\nall done")
        assert not looks_busy("tool call: bash\n" + "step\n" * 5 + "all done, 3 files")


class TestDecisionReasons:
    """Every suppression names its gate, so the cause is never a mystery."""

    def test_due_names_no_gate(self) -> None:
        """A due decision carries no blocker."""
        due, gate, _detail = reminder_decision(NOW, 0.0, 0, 0.0, default_plan())
        assert due and gate == "-"

    @pytest.mark.parametrize(
        ("args", "gate"),
        [
            ((NOW, 0.0, 0, 0.0, {**default_plan(), "enabled": False}), "disabled"),
            ((NOW, 0.0, 0, 0.0, default_plan(), True, 99), "invocation-cap"),
            ((NOW, 0.0, 99, 0.0, default_plan()), "quiet-period-cap"),
            ((NOW, NOW, 0, NOW, default_plan()), "operator-hold"),
        ],
    )
    def test_each_gate_is_named(self, args: GateArgs, gate: str) -> None:
        """ "No message appeared" has several causes; the audit must say which.

        Source: reminder.py, "Returning the gate rather than a bare ``False`` is
        what makes the suppressed case explainable."
        """
        if len(args) == 7:
            started, total = args[5], args[6]
        else:
            started, total = True, 0
        due, named, detail = reminder_decision(*args[:5], started=started, total=total)
        assert not due and named == gate and detail

    def test_not_started_names_the_missing_input(self) -> None:
        """There is no input channel to type into yet."""
        due, gate, _detail = reminder_decision(
            NOW, 0.0, 0, 0.0, default_plan(), started=False
        )
        assert not due and gate == "no-input"

    def test_a_partial_plan_degrades_instead_of_raising(self) -> None:
        """The schedule is an injection seam, so a missing key must not be a crash.

        This is the difference between a bad plan silently disabling the reminder
        and a bad plan killing the pty loop.
        """
        assert reminder_due(NOW, 0.0, 0, 0.0, {"first_s": 0.0, "backoff": 1.0})


class TestAuditTrail:
    """A suppression is recorded, and the run log is never touched."""

    def test_a_suppression_is_recorded_with_its_gate(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """The suppressed case is the one nobody can diagnose otherwise.

        The gate and its detail are both in the sidecar: "no message appeared"
        is ambiguous until you know which of the gates stopped it.
        """
        log = tmp_path / "s-task-r1.log"
        log.write_text("working\n")
        decide(log, "busy-tail")
        decide(log, "operator-hold", "12s of grace left")
        sidecar = (tmp_path / "reminders.log").read_text()
        assert "busy-tail" in sidecar
        assert "12s of grace left" in sidecar

    def test_a_suppression_never_reaches_the_terminal(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """A gate line is evidence, not news, and the operator cannot act on it.

        It used to be printed to stderr, where it landed in the middle of the
        harness's own screen output. Two different programs write those streams,
        so the line appeared at an arbitrary point in the agent's text and read
        as part of it, while asking the operator for nothing. The sidecar is
        where a suppressed reminder was always answerable from.

        Source: nudge.py, "Sidecar only, never stderr."
        """
        log = tmp_path / "s-task-r1.log"
        log.write_text("working\n")
        decide(log, "busy-tail")
        decide(log, "operator-hold", "12s of grace left")
        decide(log, "quiet-period-cap", "3 sent")
        err = capsys.readouterr().err
        assert "suppressed" not in err
        assert "busy-tail" not in err

    def test_a_delivered_reminder_is_still_visible(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """Silencing the suppressions must not silence the deliveries.

        A reminder that was typed changes what the agent is doing next, so the
        operator is owed that line; the gate that stopped one does not earn the
        same.
        """
        log = tmp_path / "s-task-r1.log"
        log.write_text("working\n")
        report(log, 1, 300.0, "NUDGE")
        assert "NUDGE" in capsys.readouterr().err

    def test_the_visible_default_is_pinned(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """A plain record() line reaches both destinations.

        ``visible`` was added so one caller could stay quiet. Its default has to
        keep the other paths printing, and it is pinned here on its own so that
        inverting the default later fails at this assertion rather than only at
        some caller's test.
        """
        log = tmp_path / "s-task-r1.log"
        log.write_text("working\n")
        record(log, "something the engine did")
        assert "something the engine did" in capsys.readouterr().err
        assert "something the engine did" in (tmp_path / "reminders.log").read_text()

    def test_an_invisible_line_still_reaches_the_sidecar(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """Turning the screen off must not turn the evidence off."""
        log = tmp_path / "s-task-r1.log"
        log.write_text("working\n")
        record(log, "quiet evidence", visible=False)
        assert capsys.readouterr().err == ""
        assert "quiet evidence" in (tmp_path / "reminders.log").read_text()

    def test_the_audit_never_writes_the_run_log(self, tmp_path: Path) -> None:
        """The run log is what the router scans for a completion."""
        log = tmp_path / "s-task-r1.log"
        log.write_text("working\n")
        decide(log, "busy-tail")
        assert "busy-tail" not in log.read_text()


class TestActivityMarker:
    """The marker a host watchdog reads, so engine chatter cannot mask a stall."""

    def test_it_records_harness_output(self, tmp_path: Path) -> None:
        """One file, in the run directory, whose mtime means output happened."""
        log = tmp_path / "s-task-r1.log"
        log.write_text("working\n")
        touch_activity(log)
        marker = tmp_path / ACTIVITY_NAME
        assert marker.is_file() and marker.read_text().startswith("harness output")

    def test_a_missing_directory_is_not_fatal(self, tmp_path: Path) -> None:
        """A watchdog marker that cannot be written must not disturb a step."""
        touch_activity(tmp_path / "gone" / "s-task-r1.log")

    def test_a_reader_never_sees_a_truncated_marker(self, tmp_path: Path) -> None:
        """The rewrite is atomic, so a concurrent reader sees old or new.

        A truncated marker is read as corruption by whatever snapshots the run
        directory, which is how a healthy run gets reported as broken. The
        reader here is a thread that opens the marker as fast as it can while
        the writer rewrites it, and every read must be a complete line.
        """
        log = tmp_path / "s-task-r1.log"
        log.write_text("working\n")
        touch_activity(log)
        marker = tmp_path / ACTIVITY_NAME
        stop = threading.Event()
        reads: list[str] = []
        failures: list[str] = []

        def reader() -> None:
            while not stop.is_set():
                try:
                    content = marker.read_text()
                except OSError as exc:  # pragma: no cover - race dependent
                    failures.append(str(exc))
                    continue
                reads.append(content)
                if not content.startswith("harness output at ") or not content.endswith(
                    "\n"
                ):
                    failures.append(repr(content))

        thread = threading.Thread(target=reader, daemon=True)
        thread.start()
        try:
            for _ in range(400):
                touch_activity(log)
        finally:
            stop.set()
            thread.join(timeout=5)
        assert reads, "the reader never got a turn; the test proves nothing"
        assert not failures, failures[:5]

    def test_no_temporary_file_is_left_behind(self, tmp_path: Path) -> None:
        """The scratch file is removed on the success path."""
        log = tmp_path / "s-task-r1.log"
        log.write_text("working\n")
        touch_activity(log)
        leftovers = [
            p.name
            for p in tmp_path.iterdir()
            if p.name != ACTIVITY_NAME and p.name != log.name
        ]
        assert leftovers == []


class TestRecoveryLine:
    """The operator's line leads with liveness, not with the command."""

    def test_it_demands_a_liveness_check_first(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """The command is still printed verbatim, but not first.

        Writing the signal for an agent that is still thinking fabricates a
        completion the system never observed, and the ledger is the phase's record
        of what happened.

        Source: quiet.py, "The command is still printed verbatim, because a correct
        command the operator has been warned about is more useful than a warning
        with no command."
        """
        log = tmp_path / "s-task-r1.log"
        nudge_stderr(log, "one of DEVELOPER_DONE", "a1b2c3d4", 600.0)
        err = capsys.readouterr().err
        assert err.index("confirm the agent is idle") < err.index("printf")
        assert "600 s" in err
        assert LIVENESS_HINT in err

    def test_a_step_with_no_nonce_says_so(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """An end step has no nonce, and the command must not invent one."""
        nudge_stderr(tmp_path / "s-task-r1.log", "a *_DONE signal", None)
        assert "printf" in capsys.readouterr().err


class TestBudgets:
    """The allowance refills on output, but never without bound."""

    def test_the_production_cap_is_documented(self) -> None:
        """A silent re-arm would type at an agent forever."""
        assert default_plan()["total_max"] == IDLE_REMIND_TOTAL_MAX
