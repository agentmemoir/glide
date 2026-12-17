# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The repair marker file, shared by the repair protocol and the commit path.

The commit path clears a marker once a normal completion lands for its step, so
the marker lives in a module that imports neither the repair protocol nor the
journal.
"""

from __future__ import annotations

import contextlib
from pathlib import Path
from typing import Any

from glide.errors import Fail
from glide.jsonio import maybe_record, read_json

# The atomic repair record, beside the resume state.
REPAIR_FILENAME = "repair.json"


def marker_path(run: Any) -> Path:
    """Return the repair marker's path for a run."""
    return Path(run.run_dir) / REPAIR_FILENAME


def read_marker(run: Any) -> dict[str, Any] | None:
    """Read the repair marker, tolerating a missing or unreadable file.

    Args:
        run: The run being driven.

    Returns:
        The record, or ``None`` when it is absent, unreadable, or not an object.
    """
    try:
        decoded = read_json(marker_path(run))
    except Fail:
        return None
    return maybe_record(decoded)


def clear_marker(run: Any) -> None:
    """Remove the repair marker, ignoring an absent file.

    Args:
        run: The run being driven.
    """
    with contextlib.suppress(OSError):
        marker_path(run).unlink(missing_ok=True)


__all__ = ["REPAIR_FILENAME", "clear_marker", "marker_path", "read_marker"]
