# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Refusals that stop a start before the run changes anything.

A start refused by its configuration, such as an unknown `--from-step` or a
missing harness map, leaves the run's records as they were. The refusal is
reported on stdout only, so the blocked outcome of an earlier attempt stays on disk.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TypeVar

from glide.errors import Fail

T = TypeVar("T")


class RefusedStart(Fail):
    """A start refused by configuration, before the run changed anything."""


def before_start(check: Callable[[], T]) -> T:
    """Run a check made before the run starts, reporting its failure as a refusal.

    Args:
        check: The check to run.

    Returns:
        What the check returns.

    Raises:
        RefusedStart: The check failed.
    """
    try:
        return check()
    except Fail as err:
        raise RefusedStart(str(err)) from err


__all__ = ["RefusedStart", "before_start"]
