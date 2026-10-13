# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The leak-scan patterns prove themselves against fixed samples.

Source: ``tests/test_no_host_leak.py``. That file owns the scan; this file owns
the proof that its patterns are live and honest. A pattern that stopped
matching would make its own scan vacuous, and a pattern that overreaches is a
scan people learn to skip — which is how a real credential gets committed.
"""

from __future__ import annotations

import re

import pytest

from test_no_host_leak import (
    HOME_PATH,
    HOST_PATH,
    HOST_POLICY,
    PHASE,
    RUN_STATE,
    SECRET,
)


@pytest.mark.parametrize(
    ("pattern", "sample"),
    [
        (HOST_PATH, "see private/example-host/pipelines/run.py"),
        (HOME_PATH, "wrote /home/example-user/notes.md"),
        (PHASE, "the file phase-000000-example.md"),
        (SECRET, 'API_KEY = "abcdef123456"'),
        (SECRET, "password: hunter2hunter2"),
        (HOST_POLICY, "reservation_id = 'rsv-1'"),
        (RUN_STATE, "wrote .harness-rotation-default-ab12cd34.json"),
    ],
)
def test_each_pattern_actually_matches(pattern: re.Pattern[str], sample: str) -> None:
    """A pattern that stopped matching would make its own test vacuous.

    This is the mirror of the "scanner reads files" test: it proves the patterns
    are live, so a green scan means "no leaks" rather than "no rules".
    """
    assert pattern.search(sample), f"{pattern.pattern} no longer matches {sample!r}"


@pytest.mark.parametrize(
    "sample",
    [
        "an ordinary sentence about phases and tokens",
        "phase-12345 is too short to be a phase number",
        "a private host project",
        "the private tree",
        "only `tests/` is the suite",
        "see docs/pipeline-format.md for the format",
        "rotation is stored beside the run",
        "api_key_here_is_a_name_not_a_value",
        "token = match.group(1)",
        "self.token_secret_cache = compute()",
        "see https://example.com/home/index.html for the layout",
    ],
)
def test_the_patterns_do_not_overreach(sample: str) -> None:
    """A leak scan that cries wolf is a leak scan people learn to skip.

    Each sample is something an honest sentence about this engine could say. None
    may match.
    """
    assert not HOST_PATH.search(sample)
    assert not HOME_PATH.search(sample)
    assert not PHASE.search(sample)
    assert not SECRET.search(sample)
    assert not HOST_POLICY.search(sample)
    assert not RUN_STATE.search(sample)
