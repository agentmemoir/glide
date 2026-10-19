# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The per-run harness plan: one model per stage, held per invocation.

A stage that declares several harness ids rotates across them, but within one
invocation the choice is fixed: every retry and every rendered prompt names the
same model, because a retry that switched models would make the run log and the
completion record disagree about who did the work.

The map lives in ``<run_dir>/harnesses.json``. The saved ``harness`` string is
the authority: an owner edit is honored at the next step boundary, with every
other entry field derived from it. An unknown id warns once and holds the last
good harness; with no last good harness at all, it stops with one exact line.
Bad JSON, a wrong shape, or a missing chosen binary stops the run
with one exact fix line, because replanning would switch a stage's model after
part of it already ran.

:mod:`glide.planentry` decides one step's entry. :mod:`glide.planstore` owns
the file. :mod:`glide.planprompt` owns the interactive choice.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol, cast

from glide.errors import Fail
from glide.harness.overlay import Overlay
from glide.harness.registry import (
    binary_for,
    is_harness_available,
    validate_harness,
)
from glide.jsonio import as_record, maybe_record
from glide.planentry import _warn_once, planned_entry  # noqa: PLC2701 - shared once-only warnings
from glide.planstore import (  # noqa: F401 - re-exported for callers of glide.plan
    PLAN_FILENAME,
    PLAN_VERSION,
    load_driver_plan,
    load_plan,
    plan_path,
    save_plan,
)

# The top-level plan keys compared to decide whether a save is needed.
COMPARED_KEYS = ("steps", "source", "rotation_key", "pipeline", "harness_overlay")


class StepSource(Protocol):
    """What the planner needs to know about a run.

    Declared as a protocol rather than an abstract base class because the planner
    is read-only over the run: it must not depend on the router's internals, and
    the router must not have to implement an interface to be plannable.

    A real run always has a run directory and a rotation key, so both are concrete
    here. ``plan_path`` still accepts ``None`` for a caller that has no directory
    yet, which is how a caller driving a run in memory saves nothing.
    """

    steps: dict[str, dict[str, Any]]
    rotation_key: str
    persist_rotation: bool
    run_id: str
    repo: Path
    run_dir: Path
    pipe_path: Path | None
    overlay: Overlay | None

    def harnesses(self, step_id: str) -> list[str]:
        """Return a step's declared harness ids, in rotation order.

        Args:
            step_id: The step id.

        Returns:
            The harness ids.
        """
        ...

    def options(
        self, step_id: str, lookup: Callable[[str], str | None]
    ) -> list[dict[str, Any]]:
        """Return a step's options with live availability.

        Args:
            step_id: The step id.
            lookup: The ``which`` implementation to use.

        Returns:
            One option mapping per declared harness id.
        """
        ...


def decide_plan(
    run: StepSource,
    *,
    saved: dict[str, Any] | None = None,
    offsets: dict[str, int] | None = None,
    lookup: Callable[[str], str | None],
    driver: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build the run's whole harness map from the stage files.

    Nothing is prompted and nothing is written: the caller decides whether to ask
    the operator and when to persist the result.

    Args:
        run: The run to plan for.
        saved: The plan already on disk, whose steps win wherever they hold.
        offsets: Rotation offsets for the steps that need a decision.
        lookup: The ``which`` implementation to use.
        driver: The sidecar snapshot of the map the driver last wrote, whose
            entries hold the last good harness when a saved id turns out not
            to be a known id.

    Returns:
        The plan.

    Raises:
        Fail: The saved plan's ``steps`` block is present but not a mapping, or
            ``harness_overlay`` is present but not ``true`` or ``false``.
    """
    # Fail closed on corrupt saved state: absent steps mean a fresh plan, but a
    # present wrong-shape block must raise rather than silently replan.
    recorded = as_record((saved or {}).get("steps"), "saved plan steps") or {}
    flag = (saved or {}).get("harness_overlay")
    if flag is not None and not isinstance(flag, bool):
        raise Fail(
            f"plan: fix {plan_path(run.run_dir) or PLAN_FILENAME}: "
            "harness_overlay must be true or false"
        )
    # An active overlay always makes the map an overlay plan; a saved false
    # flag only removes the saved marker when no overlay is active.
    overlay_plan = run.overlay is not None or flag is True
    offsets = offsets or {}
    saved_path = str(plan_path(run.run_dir)) if saved else None
    hold_steps: dict[str, Any] = {}
    if saved is not None and driver is not None:
        hold_steps = maybe_record(driver.get("steps")) or {}
    plan = {
        "version": PLAN_VERSION,
        "run_id": run.run_id,
        "pipeline": str(run.pipe_path or ""),
        "rotation_key": run.rotation_key,
        "created_at": (saved or {}).get("created_at") or _now(),
        "source": (saved or {}).get("source", "auto"),
        "steps": {
            sid: planned_entry(
                sid,
                saved_options(run, sid, recorded, lookup, overlay_plan),
                int(offsets.get(sid, 0)),
                recorded.get(sid),
                lookup,
                label=saved_path,
                hold=hold_steps.get(sid),
            )
            for sid in run.steps
        },
    }
    if overlay_plan:
        plan["harness_overlay"] = True
    return plan


def saved_options(
    run: StepSource,
    step_id: str,
    recorded: dict[str, Any],
    lookup: Callable[[str], str | None],
    use_saved: bool,
) -> list[dict[str, Any]]:
    """Keep saved overlay choices while refreshing their live availability.

    Only the option that matches the saved harness is trusted further by the
    derivation; an unused option that fails harness validation is warned once
    and dropped, so one typo'd saved entry cannot stop a run that does not
    need it. A harness-only edit may remove the option list entirely; the
    stage's own list then feeds the derivation.

    Args:
        run: The run to plan for.
        step_id: The step being planned.
        recorded: The saved plan's steps block.
        lookup: The ``which`` implementation to use.
        use_saved: Whether this step's saved options should feed the derivation.

    Returns:
        One option mapping per kept harness id.

    Raises:
        Fail: A saved entry is not an object, or an option is present but
            lacks harness and display strings, or the saved options list is
            present but empty.
    """
    if not use_saved or step_id not in recorded:
        return run.options(step_id, lookup)
    saved_path = plan_path(run.run_dir)
    prefix = f"plan: fix {saved_path}: " if saved_path else "plan: "
    entry = maybe_record(recorded[step_id])
    if entry is None:
        raise Fail(f"{prefix}saved {step_id} must be an object")
    options = entry.get("options")
    if options is None:
        return run.options(step_id, lookup)
    if not isinstance(options, list) or not options:
        raise Fail(f"{prefix}saved {step_id} options must be a nonempty list")
    label = f"{saved_path}: saved {step_id}" if saved_path else f"saved {step_id}"
    chosen = entry.get("harness")
    result: list[dict[str, Any]] = []
    for item in cast("list[object]", options):
        option = maybe_record(item)
        if option is None or not all(
            isinstance(option.get(key), str) for key in ("harness", "display")
        ):
            raise Fail(f"plan: {label} option needs harness and display strings")
        harness = str(option["harness"])
        try:
            validate_harness(harness, f"plan: {label} option")
        except Fail as err:
            # The chosen id is handled by the derivation: it warns once and
            # holds the last good harness instead of failing the run.
            if harness != chosen:
                _warn_once(
                    f"plan: {label}: saved option {harness!r} failed validation "
                    f"({err}); dropping it"
                )
            continue
        result.append(
            {
                "harness": harness,
                "display": option["display"],
                "binary": binary_for(harness),
                "available": is_harness_available(harness, lookup),
            }
        )
    return result


def saved_harness(run_dir: Path | None, step_id: str) -> str | None:
    """Return a step's saved harness string, for readers that need only that.

    A post-run tool or estimate reader reads the same saved map the driver
    used and never re-decides from rotation. A missing map or step yields
    ``None``; an unusable map raises the same one line a driver read raises.

    Args:
        run_dir: The run directory.
        step_id: The step id.

    Returns:
        The saved harness id, or ``None`` when there is none.
    """
    saved = load_plan(run_dir)
    if saved is None:
        return None
    steps = maybe_record(saved.get("steps"))
    entry = maybe_record(steps.get(step_id)) if steps is not None else None
    if entry is None or not isinstance(entry.get("harness"), str):
        return None
    return str(entry["harness"])


def plan_harnesses(
    run: StepSource,
    *,
    fresh: bool = False,
    offsets: dict[str, int] | None = None,
    lookup: Callable[[str], str | None],
) -> tuple[dict[str, Any], bool]:
    """Decide the run's harness map and report whether it changed.

    A run that already saved a plan keeps it, because a resume must not change
    models. The ``changed`` flag is ``False`` when the saved plan already says
    exactly this, so the caller leaves the file untouched. Nothing is written
    here: the caller saves once, after any ``--fresh`` archive.

    Args:
        run: The run to plan for.
        fresh: Ignore the saved plan and decide from scratch.
        offsets: Rotation offsets for the steps that need a decision.
        lookup: The ``which`` implementation to use.

    Returns:
        The plan, and whether it differs from what was saved.
    """
    saved = None if fresh else load_plan(run.run_dir)
    driver = None if saved is None else load_driver_plan(run.run_dir)
    plan = decide_plan(run, saved=saved, offsets=offsets, lookup=lookup, driver=driver)
    changed = saved is None or any(
        saved.get(key) != plan.get(key) for key in COMPARED_KEYS
    )
    return plan, changed


def render_plan(plan: dict[str, Any], path: Path | None = None) -> str:
    """Render the plan as operator-facing text, naming every skip.

    The skips are printed because an operator looking at a stage running a model
    that is not the head of its list needs to know *why*, and "it is not the head"
    with no reason looks like a bug.

    Args:
        plan: The plan to render.
        path: The plan file, when it was saved.

    Returns:
        One line per step, plus a line per skipped harness.
    """
    lines = [
        f"harness plan for {plan.get('run_id') or 'this run'} "
        f"(source: {plan.get('source', 'auto')})"
    ]
    for sid, entry in plan["steps"].items():
        lines.append(f"  {sid}: {entry['harness']} ({entry['display']})")
        for skip in entry.get("skipped", []):
            lines.append(
                f"      skipped {skip['harness']}: {skip['missing_binary']} not on PATH"
            )
    if path is not None:
        lines.append(f"  saved: {path}")
    return "\n".join(lines)


def _now() -> str:
    """Return the current UTC timestamp, second resolution.

    Returns:
        An ISO-8601 timestamp with a ``Z`` suffix.
    """
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


__all__ = [
    "COMPARED_KEYS",
    "PLAN_FILENAME",
    "PLAN_VERSION",
    "StepSource",
    "decide_plan",
    "load_plan",
    "plan_harnesses",
    "plan_path",
    "render_plan",
    "saved_harness",
    "saved_options",
    "save_plan",
]
