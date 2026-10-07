# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Live harness probes. These spend inference, so they are opt-in.

``glide selftest`` covers everything that can be asked of the machine for free.
This module is the part that cannot: actually sending a word to a model to prove
the model answers. It is only reached behind ``--live``.

Every CLI gets its **non-interactive** form here. A probe that opened a full TUI
would sit waiting for a keystroke in whatever terminal the check happened to run
in, which is the opposite of a check — and a background session that times out
leaving no log is indistinguishable from a model that never answered.
"""

from __future__ import annotations

import subprocess
from typing import Any

from glide.checkresult import check
from glide.harness.launch import resolve_harness
from glide.harness.providers import provider_for

# The live probe waits for one word, so it gets a generous budget. It spends.
LIVE_PROBE_TIMEOUT_S = 300

# The word the probe asks for. Deliberately unlikely to appear by accident, so a
# pass means the model really answered rather than echoing the instruction.
PROBE_WORD = "SELFTEST_OK"

# The instruction sent. One word, so the probe costs almost nothing even when it
# does spend.
PROBE_PROMPT = f"Reply with exactly: {PROBE_WORD}"


def probe(harness: str) -> dict[str, Any]:
    """Probe one harness with a single-word request.

    Args:
        harness: The harness id.

    Returns:
        The check result. A probe that could not be sent is a failure, not a skip:
        the operator asked to spend, and silently skipping would look like a pass.
    """
    ref = resolve_harness(harness)
    command = provider_for(ref.cli).probe_command(ref)
    if command is None:
        return check(
            f"{harness} live probe", None, "no non-interactive probe for this CLI"
        )
    try:
        result = subprocess.run(
            command + [PROBE_PROMPT],
            capture_output=True,
            text=True,
            timeout=LIVE_PROBE_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as err:
        return check(f"{harness} live probe", False, f"{type(err).__name__}: {err}")
    ok = PROBE_WORD in result.stdout
    return check(f"{harness} live probe", ok, result.stdout.strip()[:120])


def probe_all(harnesses: list[str]) -> list[dict[str, Any]]:
    """Probe every distinct harness id in a list.

    Args:
        harnesses: The harness ids, possibly with repeats.

    Returns:
        One result per distinct id, in first-seen order.
    """
    seen: set[str] = set()
    results: list[dict[str, Any]] = []
    for harness in harnesses:
        if harness in seen:
            continue
        seen.add(harness)
        results.append(probe(harness))
    return results


__all__ = ["PROBE_PROMPT", "PROBE_WORD", "probe", "probe_all"]
