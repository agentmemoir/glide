# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The shape of one harness check result.

``glide selftest`` and its ``--live`` probes both report the same unit: a named
check with a three-valued outcome. A ``None`` outcome means "could not be
answered here", which a caller reports as skipped, never as a failure. Keeping
the shape in one neutral place lets both modules build and read it without one
importing the other's private names.
"""

from __future__ import annotations

from typing import Any


def check(name: str, ok: bool | None, detail: str = "") -> dict[str, Any]:
    """Build one check result.

    Args:
        name: What was checked.
        ok: ``True``, ``False``, or ``None`` for "could not be answered here".
        detail: Human-readable evidence.

    Returns:
        The result.
    """
    return {"check": name, "ok": None if ok is None else bool(ok), "detail": detail}


__all__ = ["check"]
