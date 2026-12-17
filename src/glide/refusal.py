# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Refusals that stop a start before the run changes anything.

A start refused by its configuration, such as an unknown `--from-step` or a
missing harness map, leaves the run's records as they were. The refusal is
reported on stdout only, so the blocked outcome of an earlier attempt stays on disk.
"""

from __future__ import annotations

import contextlib
from collections.abc import Generator

from glide.errors import Aborted, Fail


class RefusedStart(Fail):
    """A start refused by configuration, before the run changed anything."""


@contextlib.contextmanager
def refused_start() -> Generator[None]:
    """Report every failure raised in the block as a refused start.

    A declined harness plan is not a refusal: it keeps its own `aborted` payload.

    Raises:
        RefusedStart: A check in the block failed. Its cause is the original
            failure, so the payload can still name a hook that refused.
    """
    try:
        yield
    except Aborted:
        raise
    except Fail as err:
        raise RefusedStart(str(err)) from err


__all__ = ["RefusedStart", "refused_start"]
