# Copyright 2026 Agent Memoir Developers (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Telling the operator that a step has gone quiet.

A step runs until it signals; there is no timeout, because only the operator
stops a step. But silence is ambiguous — "still working" and "finished and never
wrote the signal" look the same from outside — so a step that has produced
nothing for a while gets one line on stderr.

The line carries the **exact** command to run, not a description of it. An
operator who has to reconstruct the quoting will get it wrong, and a wrong signal
line is worse than none: it routes a step the agent may not have finished.
"""

from __future__ import annotations

import sys
from pathlib import Path

# How long a step may produce nothing before the recovery line is printed.
QUIET_S = 300.0


def wanted_signal(when: list[str] | None, nonce: str | None) -> str:
    """Describe the signal the engine is waiting for.

    Args:
        when: The step's routing map keys, or ``None`` for an end step.
        nonce: The per-invocation token, or ``None``.

    Returns:
        A human-readable description.
    """
    text = (
        "one of " + "/".join(when) if when else "a *_DONE/*_APPROVED/*_REJECTED signal"
    )
    return text + (f" carrying nonce {nonce}" if nonce else "")


def nudge_stderr(log_path: Path, wanted: str, nonce: str | None) -> None:
    """Print the exact recovery line for a quiet step.

    Args:
        log_path: The step's run log.
        wanted: A description of the awaited signal.
        nonce: The per-invocation token, or ``None``.
    """
    suffix = f" {nonce}" if nonce else ""
    print(
        f"glide: still no completion signal ({wanted}) in {log_path} after "
        f"{int(QUIET_S)} s idle. If the agent says it is done, tell it to "
        f"run: printf '%s\\n' '<SIGNAL>{suffix}' >> {log_path}",
        file=sys.stderr,
        flush=True,
    )


__all__ = ["QUIET_S", "nudge_stderr", "wanted_signal"]
