# Copyright 2026 Agent Memoir Developers (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Tests mined from the signal grammar's own comments.

Every test here names the comment it came from. The comments record failures that
actually happened, so each test is a case that fails if the mistake returns.
"""

from __future__ import annotations

import pytest

from glide.signals import (
    END_TOKENS,
    SIGNAL_SCAN_LINES,
    clean_line,
    find_signal,
    is_blocked,
    last_line,
    log_done,
    match_signal,
    signal_head,
)

NONCE = "9f3a2b1c"


class TestBareSignal:
    """The normative rule: a bare token on the last line."""

    def test_bare_token_matches(self) -> None:
        """A bare signal word is the normal case and must match."""
        assert match_signal("DEVELOPER_DONE", {"DEVELOPER_DONE": "next"}) == (
            "DEVELOPER_DONE"
        )

    def test_signal_with_arguments_matches(self) -> None:
        """A signal carries arguments after a space."""
        assert (
            match_signal("ADVERSARY_DONE findings=/r/f.json", {"ADVERSARY_DONE": "fix"})
            == "ADVERSARY_DONE"
        )

    def test_signal_with_colon_reason_matches(self) -> None:
        """A colon introduces a reason, which is still the same signal."""
        assert match_signal("DRAFT_DONE: ok", {"DRAFT_DONE": "next"}) == "DRAFT_DONE"

    def test_signal_mentioned_mid_line_does_not_match(self) -> None:
        """The match anchors at the start: a signal word in prose is prose.

        Source: signals.py, "match_signal anchors at the start".
        """
        assert (
            match_signal("I think DEVELOPER_DONE is next", {"DEVELOPER_DONE": "n"})
            is None
        )

    def test_end_step_accepts_only_completion_tokens(self) -> None:
        """An end step accepts ``*_DONE``/``_APPROVED``/``_REJECTED`` only.

        Source: signals.py, "End steps (no `when`) accept a *_DONE /
        *_APPROVED / *_REJECTED-style first token the same way."
        """
        for token in END_TOKENS:
            assert find_signal(f"STEP{token}", None) == f"STEP{token}"
        assert find_signal("STEP_PROGRESS", None) is None


class TestTimestampTolerance:
    """One leading ISO-8601 timestamp is stripped, and only one."""

    def test_timestamp_prefix_is_stripped(self) -> None:
        """Agents prefix their log entries with a timestamp."""
        assert clean_line("2026-09-18T02:48:45+05:30 ADVERSARY_DONE x=1") == (
            "ADVERSARY_DONE x=1"
        )

    @pytest.mark.parametrize(
        "stamp",
        [
            "2026-09-18T02:48:45Z",
            "2026-09-18T02:48:45.123Z",
            "2026-09-18T02:48:45+05:30",
            "2026-09-18T02:48:45-0800",
        ],
    )
    def test_timestamp_shapes_are_all_stripped(self, stamp: str) -> None:
        """Each accepted timestamp shape must be stripped, not just one."""
        assert clean_line(f"{stamp} STEP_DONE") == "STEP_DONE"

    def test_bare_timestamp_is_not_a_signal(self) -> None:
        """A line that is *only* a timestamp carries no signal.

        Source: self_test, "signal parse: bare timestamp untouched".
        """
        assert last_line("2026-09-18T00:00:00Z") == "2026-09-18T00:00:00Z"
        assert find_signal("2026-09-18T00:00:00Z", {"STEP_DONE": "n"}) is None

    def test_non_signal_after_timestamp_does_not_match(self) -> None:
        """Stripping a timestamp must not promote ordinary prose to a signal."""
        assert (
            match_signal(
                last_line("2026-09-18T00:00:00Z FINISH report ready"),
                {"ADVERSARY_DONE": "n"},
            )
            is None
        )

    def test_only_one_timestamp_is_stripped(self) -> None:
        """Stripping is bounded, so a nested timestamp cannot be laundered."""
        assert clean_line("2026-01-01T00:00:00Z 2026-01-01T00:00:00Z X").startswith(
            "2026-01-01T00:00:00Z"
        )


class TestScanBack:
    """The signal is scanned bottom-up over the last N non-empty lines."""

    def test_trailing_summary_does_not_hide_the_signal(self) -> None:
        """A summary after the signal must not hide it.

        Source: signals.py, "so a trailing summary or blank line cannot hide it".
        """
        assert find_signal(
            "REMEDIATOR_DONE\nall cleaned up\n", {"REMEDIATOR_DONE": "n"}
        ) == ("REMEDIATOR_DONE")

    def test_scan_depth_is_bounded(self) -> None:
        """Tolerance is bounded at ``SIGNAL_SCAN_LINES``, not unlimited.

        Source: signals.py, ``SIGNAL_SCAN_LINES = 10``. An unbounded scan would let
        a signal from early in a long run close a session hours later — the very
        thing a fresh per-invocation nonce exists to prevent.
        """
        buried = "\n".join(["STEP_DONE", *(["filler"] * (SIGNAL_SCAN_LINES + 5))])
        assert find_signal(buried, {"STEP_DONE": "n"}) is None

    def test_signal_within_depth_is_found(self) -> None:
        """A signal just inside the window is still found."""
        buried = "\n".join(["STEP_DONE", *(["filler"] * (SIGNAL_SCAN_LINES - 2))])
        assert find_signal(buried, {"STEP_DONE": "n"}) == "STEP_DONE"

    def test_empty_lines_are_skipped(self) -> None:
        """Blank lines do not consume scan depth."""
        text = "STEP_DONE\n" + "\n" * 20
        assert find_signal(text, {"STEP_DONE": "n"}) == "STEP_DONE"

    def test_summary_without_a_signal_is_not_a_signal(self) -> None:
        """Prose that merely resembles a journal entry must not route."""
        assert (
            find_signal(
                "2026-09-18T14:55:29Z | r1 | finish | F-01 stuff",
                {"REMEDIATOR_DONE": "n"},
            )
            is None
        )


class TestJournalPrefix:
    """Pipe-journal segments are stripped from the front only."""

    def test_leading_journal_segments_are_stripped(self) -> None:
        """Agents invent ``| r1 |`` prefixes despite the bare-signal rule."""
        assert clean_line("| r1 | REMEDIATOR_DONE") == "REMEDIATOR_DONE"

    def test_repeated_journal_segments_are_stripped(self) -> None:
        """Two journal segments must both go, or the signal stays hidden."""
        assert clean_line("| r1 | | r2 | STEP_DONE") == "STEP_DONE"

    def test_table_row_is_not_a_signal(self) -> None:
        """A table row mentioning a signal mid-line must not match.

        Source: self_test, "signal scan: table row is not a signal". This is the
        boundary that keeps journal tolerance from promoting a report to a
        completion.
        """
        assert (
            find_signal(
                "| Remediator | r1 | OpenCode CLI | done |", {"REMEDIATOR_DONE": "n"}
            )
            is None
        )

    def test_long_journal_cell_is_not_stripped(self) -> None:
        """The segment pattern is bounded, so ordinary prose is not eaten."""
        long_cell = "x" * 40
        assert clean_line(f"| {long_cell} | STEP_DONE") == f"| {long_cell} | STEP_DONE"


class TestNonce:
    """The per-invocation nonce is what makes a mid-run echo harmless."""

    def test_matching_nonce_is_accepted(self) -> None:
        """The normal case: the signal carries this invocation's token."""
        assert find_signal(f"REMEDIATOR_DONE {NONCE}", ["REMEDIATOR_DONE"], NONCE) == (
            f"REMEDIATOR_DONE {NONCE}"
        )

    def test_bare_echo_is_rejected(self) -> None:
        """A bare echo of the signal word must not close the session.

        Source: signals.py, "a mid-run echo of the bare signal word can neither
        close the session nor route the pipeline".
        """
        assert find_signal("REMEDIATOR_DONE", ["REMEDIATOR_DONE"], NONCE) is None

    def test_stale_nonce_is_rejected(self) -> None:
        """A token quoted from an earlier prompt is stale and must not count."""
        assert (
            find_signal("REMEDIATOR_DONE 00000000", ["REMEDIATOR_DONE"], NONCE) is None
        )

    def test_nonce_must_be_its_own_token(self) -> None:
        """A nonce glued to another token is not that token.

        Source: signals.py, "The nonce must be its own token." Matching a
        substring here would let ``x9f3a2b1cx`` satisfy a run.
        """
        assert (
            find_signal(f"REMEDIATOR_DONE a{NONCE}b", ["REMEDIATOR_DONE"], NONCE)
            is None
        )

    def test_arguments_then_nonce_are_accepted(self) -> None:
        """For a signal with arguments the nonce goes last."""
        assert (
            find_signal(
                f"ADVERSARY_DONE findings=/r/f.json {NONCE}", ["ADVERSARY_DONE"], NONCE
            )
            == f"ADVERSARY_DONE findings=/r/f.json {NONCE}"
        )

    def test_blocked_is_exempt_from_the_nonce(self) -> None:
        """A blocked signal needs no token.

        Source: signals.py, "*_BLOCKED lines need no nonce (ending as blocked is
        always operator-visible)". Requiring one would let a confused agent keep a
        genuinely blocked run from stopping.
        """
        assert (
            find_signal("X_BLOCKED: reason", ["SOME_DONE"], NONCE)
            == "X_BLOCKED: reason"
        )

    def test_blocked_head_wins_over_a_missing_nonce(self) -> None:
        """The blocked check runs before the nonce check, not after."""
        assert find_signal("X_BLOCKED", ["OTHER_DONE"], NONCE) == "X_BLOCKED"


class TestJsonSignal:
    """A structured signal object counts the same as its bare form."""

    def test_json_object_is_unfolded(self) -> None:
        """An agent may emit ``{"signal": ..., "nonce": ...}`` instead."""
        assert (
            find_signal(
                f'{{"signal": "REMEDIATOR_DONE", "nonce": "{NONCE}"}}',
                ["REMEDIATOR_DONE"],
                NONCE,
            )
            == f"REMEDIATOR_DONE {NONCE}"
        )

    def test_json_object_with_wrong_nonce_is_rejected(self) -> None:
        """Unfolding must not bypass the nonce check."""
        assert (
            find_signal(
                '{"signal": "REMEDIATOR_DONE", "nonce": "00000000"}',
                ["REMEDIATOR_DONE"],
                NONCE,
            )
            is None
        )

    def test_json_without_a_signal_key_is_ignored(self) -> None:
        """A JSON object that is not a signal must not match."""
        assert find_signal('{"findings": []}', ["REMEDIATOR_DONE"], NONCE) is None

    def test_malformed_json_passes_through(self) -> None:
        """Malformed JSON is left alone rather than half-decoded."""
        assert clean_line('{"signal": ') == '{"signal":'

    def test_json_nonce_must_be_a_string(self) -> None:
        """A non-string nonce contributes nothing rather than its repr."""
        assert clean_line('{"signal": "X_DONE", "nonce": 7}') == "X_DONE"


class TestHeads:
    """Head-token helpers, and the blocked rule that rides on them."""

    def test_trailing_colon_is_stripped(self) -> None:
        """``STEP_DONE:`` and ``STEP_DONE`` are the same head."""
        assert signal_head("STEP_DONE: ok") == "STEP_DONE"

    def test_blocked_detection(self) -> None:
        """Any head ending in ``BLOCKED`` blocks, from any step."""
        assert is_blocked("REVIEW_BLOCKED")
        assert not is_blocked("REVIEW_DONE")

    def test_empty_line_has_no_head(self) -> None:
        """An empty line yields an empty head rather than raising."""
        assert signal_head("") == ""


class TestLogDone:
    """``log_done`` is the poll's view, and must agree with the router's."""

    def test_agrees_with_find_signal(self) -> None:
        """The auto-exit poll and the router must never disagree.

        Source: signals.py, "The same predicate serves the auto-exit poll and the
        routing decision, so a session the engine would close is a session it can
        route." If these two diverged, the engine would close a session it then
        could not route, and the run would hang with the work already done.
        """
        text = f"work\nSTEP_DONE {NONCE}\n"
        assert log_done(text, ["STEP_DONE"], NONCE) == (
            find_signal(text, ["STEP_DONE"], NONCE) is not None
        )

    def test_empty_log_is_not_done(self) -> None:
        """An empty log has no signal, so the poll keeps waiting."""
        assert not log_done("", ["STEP_DONE"], NONCE)
        assert not log_done("   \n\n", ["STEP_DONE"], NONCE)
