# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""What one look at a run log accepts as blocked, and what it costs.

Source: `glide/signals.py`, `glide/runlog.py`, `glide/attach.py`,
`glide/routedecide.py` and `glide/ledger.py`.

The agent writes the log, so it decides how long a line and a log get. A blocked
line needs no nonce, so its first word has to be the blocked signal itself.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest

from glide import attach, ledger, routedecide, runlog, signals
from glide.reminder import is_signal_safe
from glide.signals import clean_line, find_signal, log_done
from steps import edge_step

NONCE = "9f3a2b1c"
SRC = Path(signals.__file__).parent


class TestBlockedIsTheWordItself:
    """Only ``BLOCKED`` and ``*_BLOCKED`` end a step as blocked."""

    @pytest.mark.parametrize(
        "line",
        [
            "UNBLOCKED the queue, continuing",
            "UNBLOCKED: the queue moves again",
            '{"signal": "UNBLOCKED"}',
        ],
    )
    def test_a_word_that_ends_the_same_way_is_prose(self, line: str) -> None:
        """A progress line about an unblocked queue does not end the step."""
        assert find_signal(f"work\n{line}\n", ["DRAFT_DONE"], NONCE) is None

    @pytest.mark.parametrize("line", ["BLOCKED", "BLOCKED: x", "DRAFT_BLOCKED: x"])
    def test_a_blocked_line_still_needs_no_nonce(self, line: str) -> None:
        """The documented blocked forms are unchanged."""
        assert find_signal(f"work\n{line}\n", ["DRAFT_DONE"], NONCE) == line

    def test_the_router_uses_the_same_test(self) -> None:
        """A declared signal that ends the same way routes on its own edge."""
        event: dict[str, Any] = {}
        step = edge_step(UNBLOCKED="next")
        run: Any = type("Run", (), {"rerun_step": "s"})()
        decision = routedecide.decide(run, "s", step, "UNBLOCKED", event)
        assert decision == {"target": "next", "via": "edge"}

    def test_the_reminder_uses_the_same_test(self) -> None:
        """Reminder text is checked for what the scan would read as blocked."""
        assert is_signal_safe("the queue is UNBLOCKED now")
        assert not is_signal_safe("write DRAFT_BLOCKED: reason")

    def test_the_rule_has_one_home(self) -> None:
        """No module repeats the suffix test, so the readers cannot disagree."""
        hits = [
            path.name
            for path in SRC.rglob("*.py")
            if re.search(r"endswith\(\"_?BLOCKED\"\)", path.read_text())
        ]
        assert hits == ["signals.py"]


class _CountedPattern:
    """A compiled pattern that counts its substitutions."""

    def __init__(self, pattern: re.Pattern[str]) -> None:
        self.pattern = pattern
        self.calls = 0

    def sub(self, repl: str, text: str, count: int = 0) -> str:
        """Substitute as the wrapped pattern does, and count the call."""
        self.calls += 1
        return self.pattern.sub(repl, text, count=count)


class TestTheCostOfOneLook:
    """A long line and a long log cost one bounded pass."""

    def test_journal_segments_go_in_one_pass(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The number of passes does not depend on the number of segments."""
        counted = _CountedPattern(signals.JOURNAL_SEG_RE)
        monkeypatch.setattr(signals, "JOURNAL_SEG_RE", counted)
        assert clean_line("| r1 | " * 500 + "DRAFT_DONE") == "DRAFT_DONE"
        assert counted.calls == 1

    @pytest.mark.parametrize(
        ("line", "cleaned"),
        [
            ("| r1 | finish | DRAFT_DONE x", "finish | DRAFT_DONE x"),
            ("| r1 | | finish | DRAFT_DONE x", "DRAFT_DONE x"),
            ("|a||b|DRAFT_DONE", "DRAFT_DONE"),
            ("|" + "a" * 33 + "| DRAFT_DONE", "|" + "a" * 33 + "| DRAFT_DONE"),
            ("| | DRAFT_DONE", "DRAFT_DONE"),
        ],
    )
    def test_the_same_segments_are_removed(self, line: str, cleaned: str) -> None:
        """One pass removes what one pass per segment removed."""
        assert clean_line(line) == cleaned

    def test_a_poll_reads_the_end_of_a_long_log(self, tmp_path: Path) -> None:
        """The scan needs the last lines, so a poll reads no more than the tail."""
        log = tmp_path / "s-task-r1.log"
        with log.open("wb") as handle:
            handle.truncate(16 * 1024 * 1024)
            handle.seek(0, 2)
            handle.write(f"\nDRAFT_DONE {NONCE}\n".encode())
        text, size = runlog.read_state(log)
        assert size == log.stat().st_size
        assert len(text) < 2 * 1024 * 1024
        assert log_done(text, ["DRAFT_DONE"], NONCE)

    def test_a_line_cut_by_the_tail_is_not_read(self, tmp_path: Path) -> None:
        """The rest of a cut line can look like a signal that nobody wrote."""
        log = tmp_path / "s-task-r1.log"
        tail = b"BLOCKED quoted in the middle of a line\nstill working\n"
        filler = b"x" * (runlog.POLL_BYTES - len(tail))
        log.write_bytes(b"The step is " + tail + filler)
        text, _ = runlog.read_state(log)
        assert text.startswith("still working")
        assert not log_done(text, ["DRAFT_DONE"], NONCE)

    def test_the_plain_loop_polls_the_same_way(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A harness without a terminal is polled through the same reader."""
        log = tmp_path / "s-task-r1.log"
        log.write_text(f"DRAFT_DONE {NONCE}\n")
        polls = iter([None, None])

        def whole_file(_path: Path) -> bytes:
            raise AssertionError("a poll read the whole log")

        class Proc:
            """A harness that ends by itself after one poll."""

            def poll(self) -> int | None:
                """Return the exit status, or ``None`` while it runs."""
                return next(polls, 0)

        monkeypatch.setattr(attach, "POLL_S", 0)
        monkeypatch.setattr(Path, "read_bytes", whole_file)
        proc: Any = Proc()
        attach.poll_loop(proc, log, ["DRAFT_DONE"], NONCE, lambda: 0)

    def test_an_artifact_above_the_limit_is_not_read(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An artifact too large to look into counts as having content."""
        artifact = tmp_path / "report.json"
        artifact.write_text(" " * 32)
        assert ledger.artifact_is_empty(artifact)
        monkeypatch.setattr(ledger, "MAX_ARTIFACT_BYTES", 16)
        assert not ledger.artifact_is_empty(artifact)
