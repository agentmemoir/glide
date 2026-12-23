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


def check_nesting(value: object) -> None:
    """Refuse a value nested past :data:`MAX_NESTING`, without recursing.

    Args:
        value: The decoded or about-to-be-encoded JSON value.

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
        if depth > MAX_NESTING:
            raise ValueError(f"nested deeper than {MAX_NESTING} levels")
        pending.extend((child, depth + 1) for child in children)


def parse_json(raw: str | bytes) -> object:
    """Decode JSON state text, with every unusable text as one error type.

    Args:
        raw: The file's text or bytes.

    Returns:
        The decoded value, nested no deeper than :data:`MAX_NESTING`.

    Raises:
        ValueError: The text does not parse, or is nested too deeply.
    """
    try:
        value: object = json.loads(raw)
    except RecursionError as err:
        raise ValueError(str(err)) from err
    check_nesting(value)
    return value
