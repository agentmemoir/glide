# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The nesting bound for JSON state files.

How deep a value the standard parser and serialiser accept depends on the
interpreter, and each fails with ``RecursionError``. One fixed bound makes a state
file readable and writable at the same depths everywhere.
"""

from __future__ import annotations

import json
from typing import cast

# Far above any record glide writes, and low enough that every supported
# interpreter can serialise a value that passes.
MAX_NESTING = 200

# The crash journal holds a whole resume snapshot one level down, so whatever
# resume.json may hold also fits in the journal.
JOURNAL_NESTING = MAX_NESTING + 1


def check_nesting(value: object, limit: int = MAX_NESTING) -> None:
    """Refuse a value nested past the limit, without recursing.

    Args:
        value: The decoded or about-to-be-encoded JSON value.
        limit: How many levels are allowed.

    Raises:
        ValueError: The value is nested too deeply.
    """
    pending: list[tuple[object, int]] = [(value, 1)]
    while pending:
        item, depth = pending.pop()
        if isinstance(item, dict):
            children = list(cast("dict[object, object]", item).values())
        elif isinstance(item, (list, tuple)):
            children = list(cast("list[object]", item))
        else:
            continue
        if depth > limit:
            raise ValueError(f"nested deeper than {limit} levels")
        pending.extend((child, depth + 1) for child in children)


def parse_json(raw: str | bytes, limit: int = MAX_NESTING) -> object:
    """Decode JSON state text, with every unusable text as one error type.

    Args:
        raw: The file's text or bytes.
        limit: How many levels of nesting are allowed.

    Returns:
        The decoded value, nested no deeper than the limit.

    Raises:
        ValueError: The text does not parse, or is nested too deeply.
    """
    try:
        value: object = json.loads(raw)
    except RecursionError as err:
        raise ValueError(str(err)) from err
    check_nesting(value, limit)
    return value
