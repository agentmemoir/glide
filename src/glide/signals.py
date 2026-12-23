# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The completion-signal grammar.

A step ends when the agent writes one line to its run log. That line is the only
thing the router trusts, and it is written by a language model, so the parser is
deliberately more tolerant than the rule it enforces:

* the normative rule is *signal last, nothing after it*;
* the parser tolerates a leading ISO-8601 timestamp, leading pipe-journal
  segments, and a trailing summary line, because each of those has actually
  hidden the signal and stalled a run.

Tolerance is one-directional. Extra decoration is stripped from the *front* of
a line, never the back, and a signal mentioned mid-line never matches. That
keeps a real summary from being promoted to a completion.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from pathlib import Path

from glide.jsonio import maybe_record

# Completion tokens accepted by an end step (a step with no `when` routing
# map). A routing step matches its own `when` keys instead.
END_TOKENS = ("_DONE", "_APPROVED", "_REJECTED")

# Scan-back tolerance. The signal is matched against the last N non-empty log
# lines, bottom-up, so a trailing summary or a blank line cannot hide it. This
# is tolerance, not permission: stage files still require the signal last.
SIGNAL_SCAN_LINES = 10

# Console output carries ANSI escapes and carriage-return redraws. Both are
# stripped before the console capture is scanned for a signal.
ANSI_RE = re.compile(
    r"\x1b\[[0-9;?]*[a-zA-Z]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"
    r"|\x1b[()][0-9A-B]|\x1b[78>=<]|\r"
)

# Leading ISO-8601 timestamp (log-entry style) that agents may prefix to the
# final signal line. One is stripped; a bare timestamp is not a signal.
TS_PREFIX_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?\s+"
)

# Leading pipe-journal segments ("| r1 | finish | ...") that agents invent
# despite the bare-signal rule. Only *leading* "| xxx |" chunks are removed, so
# a table row that mentions a signal mid-line still does not match.
JOURNAL_SEG_RE = re.compile(r"^(?:\|\s*[^|]{1,32}\|\s*)+")


def clean_line(line: str) -> str:
    """Normalise one raw log line into the text the matcher sees.

    Order matters: one timestamp, then the JSON-signal unfolding, then every
    leading journal segment. The segments go in one pass, because the agent
    decides how many a line holds and one pass per segment is quadratic.

    Args:
        line: One raw line from the run log or console capture.

    Returns:
        The line as the matcher will compare it.
    """
    text = TS_PREFIX_RE.sub("", (line or "").strip(), count=1)
    text = _signal_tokens(text)
    return JOURNAL_SEG_RE.sub("", text, count=1).strip()


def _signal_tokens(line: str) -> str:
    """Unfold a JSON signal object into its bare token form.

    An agent may write ``{"signal": "X_DONE", "nonce": "ab"}`` instead of
    ``X_DONE ab``. Both mean the same thing, so the object is reduced to its
    tokens. A JSON object that is not a signal, and malformed JSON, both pass
    through untouched and therefore do not match.

    Args:
        line: The already timestamp-stripped line.

    Returns:
        ``"<signal> <nonce>"`` for a signal object, else the input unchanged.
    """
    text = (line or "").strip()
    if not (len(text) >= 2 and text.startswith("{") and text.endswith("}")):
        return text
    try:
        decoded = json.loads(text)
    except (ValueError, RecursionError):
        return text
    payload = maybe_record(decoded)
    if payload is not None and isinstance(payload.get("signal"), str):
        extra = payload.get("nonce")
        return f"{payload['signal']} {extra if isinstance(extra, str) else ''}".strip()
    return text


def signal_head(line: str) -> str:
    """Return a signal line's first token, without a trailing colon.

    Args:
        line: A signal line, already cleaned.

    Returns:
        The head token, or ``""`` when the line is empty.
    """
    parts = (line or "").split()
    return parts[0].rstrip(":") if parts else ""


def is_blocked(head: str) -> bool:
    """True when a signal head ends the run as blocked.

    Any step may signal blocked, and the check is on the *token*, so
    ``REVIEW_BLOCKED: out of budget`` blocks from any step. A blocked line needs
    no nonce, so the token must be ``BLOCKED`` or end in ``_BLOCKED``: a word that
    only happens to end the same way, like ``UNBLOCKED``, is prose.

    Args:
        head: The line's first token.

    Returns:
        Whether the run must end as blocked.
    """
    return head == "BLOCKED" or head.endswith("_BLOCKED")


def match_signal(line: str, when: Sequence[str]) -> str | None:
    """Match a cleaned line against a step's routing map.

    The match anchors at the start of the line. A signal is the bare token,
    the token plus arguments separated by a space, or the token plus a colon
    and a reason. A signal word appearing later in the line is prose.

    Args:
        line: The cleaned candidate line.
        when: The step's signal-to-target mapping.

    Returns:
        The matched signal key, or ``None``.
    """
    for sig in when:
        if line == sig or line.startswith(sig + " ") or line.startswith(sig + ":"):
            return sig
    return None


def find_signal(
    text: str, when: Sequence[str] | None, nonce: str | None = None
) -> str | None:
    """Scan the last non-empty log lines bottom-up for a completion signal.

    The same predicate serves the auto-exit poll and the routing decision, so a
    session the engine would close is a session it can route.

    A ``*_BLOCKED`` head is returned before the nonce test: ending as blocked is
    always operator-visible, so it must not depend on the agent having quoted a
    token correctly.

    Args:
        text: The whole run log.
        when: The step's declared signal names, or ``None`` for an end step.
        nonce: The per-invocation token, or ``None`` to skip that check.

    Returns:
        The cleaned signal line, or ``None``.
    """
    lines = [line for line in (text or "").splitlines() if line.strip()]
    for raw in reversed(lines[-SIGNAL_SCAN_LINES:]):
        line = clean_line(raw)
        if not line:
            continue
        head = signal_head(line)
        if is_blocked(head):
            return line
        # The nonce must be its own token. A signal quoted from an earlier
        # prompt carries that invocation's token, so a stale echo can neither
        # close this session nor route this pipeline.
        if nonce is not None and nonce not in line.split():
            continue
        if when and match_signal(line, when):
            return line
        if not when and head.endswith(END_TOKENS):
            return line
    return None


def log_done(text: str, when: Sequence[str] | None, nonce: str | None = None) -> bool:
    """True when a completion signal is visible in a run log.

    Args:
        text: The whole run log.
        when: The step's declared signal names, or ``None`` for an end step.
        nonce: The per-invocation token, or ``None`` to skip that check.

    Returns:
        Whether the log carries a usable signal.
    """
    return find_signal(text, when, nonce) is not None


def last_line(text: str) -> str:
    """Return the final non-empty line, with one leading timestamp removed.

    Used for operator-facing error text, where a raw timestamp prefix would hide
    the actual last line.

    Args:
        text: The whole run log.

    Returns:
        The last meaningful line, or ``""``.
    """
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    if not lines:
        return ""
    return TS_PREFIX_RE.sub("", lines[-1], count=1)


def clean_mirror(data: bytes | bytearray | str) -> str:
    """Decode console bytes and strip escape sequences for matching.

    Args:
        data: Raw console bytes, or already-decoded text.

    Returns:
        The text with ANSI sequences and carriage returns removed.
    """
    if isinstance(data, bytes | bytearray):
        text = bytes(data).decode("utf-8", errors="replace")
    else:
        text = data or ""
    return ANSI_RE.sub("", text)


def find_console_signal(
    capture: bytes | bytearray | str,
    when: Sequence[str] | None,
    nonce: str | None = None,
) -> str | None:
    """Find a completion signal in a TUI console capture.

    The run-log scanner reads whole lines and anchors at the start of one. A
    console is not line-structured text: a TUI positions each token with cursor
    escapes and rarely emits a newline, so a signal that reaches only the
    console sits in the middle of one enormous line. Cleaning the capture then
    *deletes* those escapes, which can also join the signal word and its nonce
    with no separator left between them (``DEVELOPER_DONE<nonce>``).

    This scans the whole capture as whitespace-separated tokens instead, and
    accepts the nonce as the next token or as the tail of the signal token. The
    per-invocation nonce is still required, so a stale mention of the signal
    word elsewhere in the console cannot close the session. A blocked
    completion is read from the run log alone: ``*_BLOCKED`` needs no nonce, and
    the console carries the agent's own tool output and the echoed task text, so
    a stray ``BLOCKED:`` here would end a step that is still working.

    Args:
        capture: The raw console bytes, or already-decoded text.
        when: The step's routing map keys, or ``None`` for an end step.
        nonce: The per-invocation token, or ``None`` to skip that check.

    Returns:
        The signal line, or ``None``.
    """
    tokens = clean_mirror(capture).split()
    for index, raw in enumerate(tokens):
        token = raw.strip("'\"`")
        head = token.rstrip(":")
        joined = False
        if nonce is not None and token.endswith(nonce):
            joined = True
            head = head[: -len(nonce)].rstrip(":")
        if is_blocked(head):
            # A blocked completion is read from the run log alone. *_BLOCKED
            # needs no nonce, and the console carries the agent's own tool
            # output and the echoed task text, so a stray "BLOCKED:" here would
            # end the step while it is still working.
            continue
        if when:
            matched = next(
                (sig for sig in when if head == sig or head.startswith(sig + ":")),
                None,
            )
        else:
            matched = head if head.endswith(END_TOKENS) else None
        if matched is None:
            continue
        if nonce is None or nonce in tokens[index + 1 : index + 3] or joined:
            return f"{matched} {nonce}".strip() if nonce else matched
    return None


def tail_text(path: str, limit: int) -> str:
    """Return the last ``limit`` bytes of a file, decoded lossily.

    Only the tail is read: the console capture is unbounded and the signal can
    only be near its end.

    Args:
        path: The capture file.
        limit: How many trailing bytes to read.

    Returns:
        The decoded tail, or ``""`` when the file cannot be read.
    """
    try:
        with Path(path).open("rb") as handle:
            handle.seek(0, 2)
            handle.seek(max(0, handle.tell() - limit))
            return handle.read().decode("utf-8", errors="replace")
    except OSError:
        return ""


__all__ = [
    "ANSI_RE",
    "END_TOKENS",
    "SIGNAL_SCAN_LINES",
    "TS_PREFIX_RE",
    "clean_line",
    "clean_mirror",
    "find_console_signal",
    "find_signal",
    "is_blocked",
    "last_line",
    "log_done",
    "match_signal",
    "signal_head",
    "tail_text",
]
