# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Deciding one step's entry in the per-run harness plan.

A step's entry answers three questions at once: which harness runs it, which
entries the availability walk passed over on the way there, and what counter the
accepted invocation should persist. Keeping all three in one function is what
stops them drifting — a skip recorded without its counter, or a counter that
does not account for the skips, would make the next run retry a head already
known to be missing.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any, cast

from glide.errors import HarnessUnavailable
from glide.harness.registry import (
    binary_for,
    is_harness_available,
    select_harness,
    validate_harness,
)
from glide.jsonio import maybe_record

# The keys an option carries, and therefore the keys a saved plan preserves.
OPTION_KEYS = ("harness", "display", "binary", "available")

# The keys that make a recorded entry's counters trustworthy.
COUNT_KEYS = ("index", "next_count")


def stored_options(options: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Reduce options to the keys worth persisting.

    Args:
        options: The live options.

    Returns:
        New mappings holding only the persisted keys.
    """
    return [{key: option[key] for key in OPTION_KEYS} for option in options]


def plan_entry(
    step_id: str,
    options: list[dict[str, Any]],
    offset: int,
    lookup: Callable[[str], str | None],
) -> dict[str, Any]:
    """Decide one step's harness: the first installed option from ``offset``.

    The same walk the invoke-time selection uses, recorded with what it walked
    over, so the banner, the run event, and the saved plan all name the same
    skips. Raises before anything is invoked when nothing is installed.

    Args:
        step_id: The step being planned.
        options: The step's options with live availability.
        offset: The rotation offset to start from.
        lookup: The ``which`` implementation to use.

    Returns:
        The plan entry.

    Raises:
        HarnessUnavailable: No option for this step has its CLI installed. The
            halt happens here, before any task, log, ledger, or resume file
            exists, so installing the CLI and resuming retries the same step.
    """
    harnesses = [option["harness"] for option in options]
    index = select_harness(harnesses, offset, lookup)
    if index is None:
        raise HarnessUnavailable(step_id, harnesses, binary_for)
    walked = (index - offset) % len(options)
    chosen = options[index]
    return {
        "index": index,
        "harness": chosen["harness"],
        "display": chosen["display"],
        "offset": offset,
        # The accepted invocation persists offset + skips + 1, so a later run
        # does not retry a head already known to be missing.
        "next_count": offset + walked + 1,
        "skipped": [
            {
                "harness": options[(offset + skip) % len(options)]["harness"],
                "missing_binary": options[(offset + skip) % len(options)]["binary"],
            }
            for skip in range(walked)
        ],
        "options": stored_options(options),
        "selected_by": "runner",
    }


def usable_counts(recorded: dict[str, Any], options: list[dict[str, Any]]) -> bool:
    """Whether a recorded entry's index and counter can be trusted.

    ``bool`` is an ``int`` subclass, so a recorded ``True`` would otherwise pass
    an integer check and be used as the counter ``1``.

    Args:
        recorded: The saved entry.
        options: The step's current options.

    Returns:
        Whether the recorded choice is still meaningful.
    """
    for key in COUNT_KEYS:
        value = recorded.get(key)
        if not isinstance(value, int) or isinstance(value, bool):
            return False
    index = recorded["index"]
    if recorded["next_count"] < 0 or not 0 <= index < len(options):
        return False
    if options[index]["harness"] != recorded.get("harness"):
        return False
    return isinstance(recorded.get("skipped", []), list)


def validate_saved_harnesses(
    recorded: dict[str, Any], step_ids: Iterable[str], saved_path: Path | None
) -> None:
    """Validate saved harness strings before any stage availability lookup."""
    for step_id in step_ids:
        entry = maybe_record(recorded.get(step_id))
        if entry is None:
            continue
        label = (
            f"plan: {saved_path}: saved {step_id}" if saved_path else f"saved {step_id}"
        )
        harness = entry.get("harness")
        if isinstance(harness, str):
            validate_harness(harness, f"{label} harness")
        options = entry.get("options")
        if isinstance(options, list):
            for item in cast("list[object]", options):
                option = maybe_record(item)
                if option is None:
                    continue
                harness = option.get("harness")
                if isinstance(harness, str):
                    validate_harness(harness, f"{label} option")


def planned_entry(
    step_id: str,
    options: list[dict[str, Any]],
    offset: int,
    recorded: Any,
    lookup: Callable[[str], str | None],
) -> dict[str, Any]:
    """One step's plan entry, keeping a recorded choice that still holds.

    A saved plan is the run's model map, so a recorded harness survives as long as
    the stage still declares it *and* its CLI is still installed. It is re-decided
    from the rotation offset only when the run has no plan for this step, a
    pipeline edit dropped the id, or the binary went away. Availability in the
    record is always refreshed from the live PATH rather than trusted, so a
    recorded ``available: true`` cannot invoke a CLI that has since been
    uninstalled.

    Args:
        step_id: The step being planned.
        options: The step's current options.
        offset: The rotation offset for a step that needs deciding.
        recorded: The saved entry for this step, or ``None``.
        lookup: The ``which`` implementation to use.

    Returns:
        The plan entry to use for this run.
    """
    kept = maybe_record(recorded)
    if kept is not None and usable_counts(kept, options):
        chosen = next((o for o in options if o["harness"] == kept["harness"]), None)
        if chosen is not None and is_harness_available(chosen["harness"], lookup):
            entry = dict(kept)
            entry["display"] = chosen["display"]
            entry["options"] = stored_options(options)
            return entry
    return plan_entry(step_id, options, offset, lookup)


__all__ = [
    "COUNT_KEYS",
    "OPTION_KEYS",
    "plan_entry",
    "planned_entry",
    "stored_options",
    "usable_counts",
    "validate_saved_harnesses",
]
