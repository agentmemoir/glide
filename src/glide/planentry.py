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

from collections.abc import Callable, Sequence
from typing import Any

from glide.cliparse import note
from glide.errors import Fail, HarnessUnavailable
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


# Warnings already printed, so each fires once per process even across the
# per-round re-reads.
_WARNED: set[str] = set()


def _warn_once(text: str) -> None:
    """Print an operator warning to stderr, once per process.

    Args:
        text: The warning line. It must name the file, the step, and the id.
    """
    if text in _WARNED:
        return
    _WARNED.add(text)
    note(text)


def _check_counter_shape(
    step_id: str, recorded: dict[str, Any], label: str | None = None
) -> None:
    """Stop on a saved counter field that is present but the wrong type.

    A harness-only edit leaves the counters alone, so a well-typed counter is
    ignored and re-derived; a wrongly typed one is corruption, and deriving
    over it would hide a damaged record.

    Args:
        step_id: The step the entry belongs to, for the message.
        recorded: The saved entry.
        label: The plan file's path, for the fix line; ``None`` in memory.

    Raises:
        Fail: A counter field is present but not the right type.
    """
    prefix = f"plan: fix {label}: " if label else "plan: "
    for key in ("index", "offset", "next_count"):
        value = recorded.get(key)
        if value is not None and (
            isinstance(value, bool) or not isinstance(value, int)
        ):
            raise Fail(f"{prefix}saved {step_id} counters are unusable")
    skipped = recorded.get("skipped")
    if skipped is not None and not isinstance(skipped, list):
        raise Fail(f"{prefix}saved {step_id} counters are unusable")


def derive_saved_entry(
    step_id: str,
    recorded: dict[str, Any],
    options: list[dict[str, Any]],
    lookup: Callable[[str], str | None],
    label: str | None = None,
    declared: Sequence[dict[str, Any]] = (),
) -> dict[str, Any] | None:
    """Derive one step's entry from its saved harness string.

    The saved ``harness`` is the authority. The recorded ``index``, ``display``,
    and counters are evidence for the derivation, never gates on the edit: a
    stale index or a missing display is re-derived from the stage's options, so
    a harness-only edit is enough. An id that neither the stage file nor the
    harness overlay lists for the step stops the run: the map picks from the
    declared harnesses and never adds one. The derivation follows an operator
    pick: no skips, ``offset`` and ``next_count`` set from the derived index,
    because the choice was made, not forced by a missing binary.

    Args:
        step_id: The step being planned.
        recorded: The saved entry.
        options: The step's current options with live availability.
        lookup: The ``which`` implementation to use.
        label: The plan file's path, for messages; ``None`` for an in-memory run.
        declared: Every option the run declares for the step, for a saved harness
            that ``options`` leaves out.

    Returns:
        The derived entry, or ``None`` when there is no usable saved harness:
        the caller then holds the last good harness or re-decides the step.

    Raises:
        Fail: A saved counter field is present but the wrong type, the run does
            not declare the saved harness for the step, or its CLI binary is
            missing. Each stops the run at the next step boundary rather than
            picking another model.
    """
    harness = recorded.get("harness")
    if not isinstance(harness, str) or not harness:
        return None
    where = f"{label}: saved {step_id}" if label else f"saved {step_id}"
    _check_counter_shape(step_id, recorded, label)
    try:
        validate_harness(harness, f"plan: {where} harness")
    except Fail as err:
        _warn_once(
            f"plan: {where}: saved harness {harness!r} is not a known harness "
            f"id ({err})"
        )
        return None
    chosen = next((o for o in (*options, *declared) if o["harness"] == harness), None)
    if chosen is None:
        raise Fail(
            f"plan: {where}: harness {harness!r} is not declared for this step; to "
            "use it, add it to the harness list in the step's stage file or to "
            f"stages.{step_id} in the harness overlay"
        )
    if not is_harness_available(harness, lookup):
        raise Fail(f"plan: {where}: install {binary_for(harness)}")
    if chosen not in options:
        options = [*options, chosen]
    index = next(i for i, o in enumerate(options) if o["harness"] == harness)
    entry = dict(recorded)
    entry.update(
        {
            "index": index,
            "harness": harness,
            "display": chosen["display"],
            "offset": index,
            "next_count": index + 1,
            "skipped": [],
            "options": stored_options(options),
        }
    )
    if entry.get("selected_by") != "operator":
        entry["selected_by"] = "saved"
    return entry


def planned_entry(
    step_id: str,
    options: list[dict[str, Any]],
    offset: int,
    recorded: Any,
    lookup: Callable[[str], str | None],
    label: str | None = None,
    hold: dict[str, Any] | None = None,
    declared: Sequence[dict[str, Any]] = (),
) -> dict[str, Any]:
    """One step's plan entry, keeping the saved harness wherever it holds.

    A saved plan is the run's model map, so a recorded harness survives: the
    saved ``harness`` string is the authority, and :func:`derive_saved_entry`
    rebuilds the rest of the entry around it. The recorded index, display, and
    counters are evidence, not gates, so a harness-only edit is honored without
    touching any other field. When the saved harness is not a known id, the
    caller's ``hold`` entry — the last good harness — is derived instead. With
    no last good harness at all, the run stops with one exact line: an unknown
    id never re-decides from the rotation offset. Availability always comes
    from the live PATH rather than the record, so a recorded
    ``available: true`` cannot invoke a CLI that has since been uninstalled; a
    missing chosen binary is a stop, not a skip.

    Args:
        step_id: The step being planned.
        options: The step's current options.
        offset: The rotation offset for a step that needs deciding.
        recorded: The saved entry for this step, or ``None``.
        lookup: The ``which`` implementation to use.
        label: The plan file's path, for messages; ``None`` for an in-memory run.
        hold: The last good entry for this step, when one exists, held when the
            saved harness turns out not to be a known id.
        declared: Every option the run declares for the step, for a saved harness
            that ``options`` leaves out.

    Returns:
        The plan entry to use for this run.
    """
    kept = maybe_record(recorded)
    if kept is not None:
        harness = kept.get("harness")
        if isinstance(harness, str) and harness:
            derived = derive_saved_entry(
                step_id, kept, options, lookup, label, declared
            )
            if derived is not None:
                return derived
            held = maybe_record(hold)
            if held is not None and held.get("harness") != harness:
                derived = derive_saved_entry(
                    step_id, held, options, lookup, label, declared
                )
                if derived is not None:
                    return derived
            # C3 is absolute: an unknown chosen id never re-decides from the
            # rotation order. With a last good harness the run holds it; with
            # none — no earlier entry in this process and no sidecar — it
            # stops with one exact line, like the other owned stops.
            if label:
                raise Fail(
                    f"plan: fix {label}: unknown harness id {harness!r} "
                    f"for step {step_id}"
                )
            raise Fail(f"plan: unknown harness id {harness!r} for step {step_id}")
        # A present entry stripped of its harness id is not an edit to
        # honor: it re-decides, but loudly, so the operator sees why the
        # model changed.
        where = f"{label}: saved {step_id}" if label else f"saved {step_id}"
        _warn_once(
            f"plan: {where}: saved entry has no usable harness string; "
            "re-deciding this step from the rotation order"
        )
    return plan_entry(step_id, options, offset, lookup)


__all__ = [
    "COUNT_KEYS",
    "OPTION_KEYS",
    "derive_saved_entry",
    "plan_entry",
    "planned_entry",
    "stored_options",
]
