# Copyright 2026 Agent Memoir Developers (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""One normalised shape for what a harness call cost, whatever the CLI.

Every CLI records its own usage under its own field names: one nests a ``cache``
object, another uses flat ``cacheReadTokens`` names, a third omits cost entirely.
Anything that wants to reason about spend would otherwise need one parser per
CLI. This module is the single place that knows those differences, so callers
read one record type and the per-CLI spellings stay private to their readers.

Two rules shape what is recorded here.

**Cost is not evidence that a call exists.** On some providers every cost field
reads zero while the cached-read count is populated, so cost cannot be used to
decide whether a record is real. ``cached_read`` is the reliable field.

**Missing fields are zero, never absent.** A reader that cannot see a field
reports ``0`` for it, because a caller summing tokens must not have to
distinguish "no usage" from "this CLI does not report that".
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, field
from typing import cast


@dataclass(frozen=True, slots=True)
class CallUsage:
    """What one model call consumed.

    Attributes:
        input_tokens: Uncached prompt tokens the provider billed at full rate.
        output_tokens: Generated tokens. Never cacheable on any route we use.
        cached_read: Prompt tokens served from the provider's cache. This is the
            field that decides the bill, because a cached read costs a small
            fraction of a miss.
        cached_write: Prompt tokens written into the cache. Reported by some
            CLIs and ``0`` by the rest.
        cost: What the provider reported for the call, or ``0.0``. Never use it
            to detect a record; see the module docstring.
        model: The model id as the CLI spelled it.
        provider: The provider id, or ``""`` when the CLI does not separate one.
    """

    input_tokens: int = 0
    output_tokens: int = 0
    cached_read: int = 0
    cached_write: int = 0
    cost: float = 0.0
    model: str = ""
    provider: str = ""


@dataclass(frozen=True, slots=True)
class Usage:
    """Every call recorded for one step, plus their sum.

    Attributes:
        calls: One entry per model call, in the order the CLI recorded them.
    """

    calls: tuple[CallUsage, ...] = field(default_factory=tuple)

    @property
    def total(self) -> CallUsage:
        """Return the per-field sum of every call.

        Returns:
            One record whose numeric fields are sums and whose model and provider
            are empty, because a sum has no single model.
        """
        return CallUsage(
            input_tokens=sum(call.input_tokens for call in self.calls),
            output_tokens=sum(call.output_tokens for call in self.calls),
            cached_read=sum(call.cached_read for call in self.calls),
            cached_write=sum(call.cached_write for call in self.calls),
            cost=sum(call.cost for call in self.calls),
        )

    @property
    def cache_hit_rate(self) -> float | None:
        """Return the share of prompt tokens served from cache.

        Returns:
            A ratio in ``0.0``–``1.0``, or ``None`` when no prompt tokens were
            billed at all, because there is no ratio to report.
        """
        prompt = self.total.cached_read + self.total.input_tokens
        if prompt <= 0:
            return None
        return self.total.cached_read / prompt


def as_int(value: object) -> int:
    """Coerce one CLI-reported token count to an int.

    Args:
        value: The reported value, of unknown type.

    Returns:
        The value as a non-negative int; ``0`` when it is absent or unusable.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return 0
    try:
        number = int(value)
    except (ValueError, OverflowError):
        return 0
    return number if number > 0 else 0


def as_float(value: object) -> float:
    """Coerce one CLI-reported cost to a float.

    Args:
        value: The reported value, of unknown type.

    Returns:
        The value as a non-negative finite float; ``0.0`` when absent or unusable.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return 0.0
    try:
        number = float(value)
    except (ValueError, OverflowError):
        return 0.0
    if not math.isfinite(number):
        return 0.0
    return number if number > 0 else 0.0


def as_mapping(value: object) -> dict[str, object]:
    """Narrow one decoded JSON value to a string-keyed mapping.

    JSON is the only thing decoded here, and it only ever produces string keys,
    so this asserts the one invariant a type checker cannot infer. Anything that
    is not an object becomes an empty mapping, which callers read as "absent".

    Args:
        value: A decoded JSON value.

    Returns:
        The value as a string-keyed mapping, or ``{}``.
    """
    if isinstance(value, dict):
        # `isinstance` proves the value is a dict but not that its keys are
        # strings, so the keys are coerced rather than assumed. JSON always
        # produces strings; the cast only tells the checker that too.
        mapping = cast("dict[object, object]", value)
        return {str(key): item for key, item in mapping.items()}
    return {}


def as_items(value: object) -> list[object]:
    """Narrow one decoded JSON value to a list of items.

    Args:
        value: A decoded JSON value.

    Returns:
        The value's items, or ``[]`` when it is not a list.
    """
    if isinstance(value, list):
        return cast("list[object]", value)
    return []


def call_from_mapping(record: object) -> CallUsage:
    """Build one record from either known CLI spelling.

    Both real shapes are handled: a nested ``cache`` object under ``tokens``
    (OpenCode) and flat ``cacheReadTokens`` names (Command Code). A flat
    ``cache`` key is also accepted, because some CLIs nest without wrapping the
    rest in ``tokens``.

    Args:
        record: One usage object as the CLI wrote it.

    Returns:
        The normalised record, with ``0`` for anything absent.
    """
    row = as_mapping(record)
    tokens = as_mapping(row.get("tokens")) or row
    cache = as_mapping(tokens.get("cache")) or tokens
    return CallUsage(
        input_tokens=as_int(tokens.get("input", tokens.get("inputTokens"))),
        output_tokens=as_int(tokens.get("output", tokens.get("outputTokens"))),
        cached_read=as_int(
            cache.get("read", cache.get("cacheReadTokens", row.get("cacheReadTokens")))
        ),
        cached_write=as_int(
            cache.get(
                "write", cache.get("cacheWriteTokens", row.get("cacheWriteTokens"))
            )
        ),
        cost=as_float(row.get("cost", row.get("costUsd"))),
        model=str(row.get("model") or row.get("modelID") or ""),
        provider=str(row.get("provider") or row.get("providerID") or ""),
    )


def _model_pair(record: object) -> tuple[str, str]:
    """Read a model and provider, including the nested spelling.

    Args:
        record: One message object as the CLI wrote it.

    Returns:
        ``(model, provider)``, each ``""`` when absent.
    """
    row = as_mapping(record)
    nested = as_mapping(row.get("model"))
    if nested:
        return str(nested.get("id") or ""), str(nested.get("providerID") or "")
    return call_from_mapping(row).model, call_from_mapping(row).provider


def calls_from_export(payload: object) -> Usage:
    """Build a usage record from one ``session export`` document.

    The exported shape is a ``messages`` array where each entry keeps its usage
    under ``tokens``. Entries without usage are user turns and are skipped, so
    the count is model calls rather than messages.

    Args:
        payload: The parsed export document.

    Returns:
        Every call the document records, in order.
    """
    calls: list[CallUsage] = []
    for message in as_items(as_mapping(payload).get("messages")):
        row = as_mapping(message)
        record = as_mapping(row.get("tokens"))
        if not record:
            continue
        record["cost"] = row.get("cost")
        model, provider = _model_pair(row)
        record["model"], record["provider"] = model, provider
        calls.append(call_from_mapping(record))
    return Usage(tuple(calls))


def _finite(value: float) -> float:
    """Return a JSON-safe float, replacing non-finite values with zero."""
    return value if math.isfinite(value) else 0.0


def usage_line(usage: Usage) -> str:
    """Render one usage record as a single JSON line.

    One line per call keeps the file appendable while a run is still going, so a
    reader never has to parse a partial document.

    Args:
        usage: The calls to record.

    Returns:
        A JSON object with the total and the per-call list.
    """
    total = asdict(usage.total)
    total["cost"] = _finite(float(total.get("cost", 0.0)))
    calls: list[dict[str, object]] = []
    for call in usage.calls:
        row = asdict(call)
        row["cost"] = _finite(float(row.get("cost", 0.0)))
        calls.append(row)
    hit_rate = usage.cache_hit_rate
    return json.dumps(
        {
            "total": total,
            "cache_hit_rate": None if hit_rate is None else _finite(hit_rate),
            "calls": calls,
        },
        sort_keys=True,
        allow_nan=False,
    )


__all__ = [
    "CallUsage",
    "Usage",
    "as_float",
    "as_int",
    "as_items",
    "as_mapping",
    "call_from_mapping",
    "calls_from_export",
    "usage_line",
]
