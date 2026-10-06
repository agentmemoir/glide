# Copyright 2026 Agent Memoir Developers (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Builders for plan tests: option lists and pinned PATH lookups.

A plan entry is decided entirely from an options list and a ``which``
callable, so both can be built directly. That keeps every plan test free of a
real PATH, a real CLI, and a pipeline on disk.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any


def options(*harnesses: str, available: set[str] | None = None) -> list[dict[str, Any]]:
    """Build plan options for a set of harness ids.

    Args:
        *harnesses: The harness ids, in rotation order.
        available: The ids to mark installed; defaults to all of them.

    Returns:
        One option mapping per id.
    """
    ok = available if available is not None else set(harnesses)
    return [
        {
            "harness": h,
            "display": f"Display {h}",
            "binary": h.split(":", 1)[0],
            "available": h in ok,
        }
        for h in harnesses
    ]


def always(name: str | None) -> Callable[[str], str | None]:
    """Return a PATH lookup that finds exactly one executable.

    Args:
        name: The executable to report as found.

    Returns:
        The lookup callable.
    """

    def lookup(candidate: str) -> str | None:
        """Report ``candidate`` found only when it is the pinned name."""
        return f"/stub/{candidate}" if candidate == name else None

    return lookup
