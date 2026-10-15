# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The per-run harness plan: one model per stage, decided before the job starts.

A stage that declares several harness ids rotates across them, but **within one
run the choice is fixed**. Every round of a loop step, every retry, and every
rendered prompt names the same model. Two reasons:

* A run is a conversation between steps. Step two reading a context written by one
  model and being run by another invites exactly the "the model changed mid-review"
  finding that rotation exists to prevent.
* A retry that silently switched models would make the run log and the completion
  record disagree about who did the work.

So the whole map is decided once, before the first harness starts, and written to
``<run_dir>/harnesses.json``. Two producers, one outcome: the engine decides it
alone from the rotation order, or the operator picks each stage's slot. Downstream
nothing can tell the difference.

The plan is **fail-closed**. A plan that is present but unreadable stops the run
rather than being silently replaced, because replanning mid-run would switch a
stage's model after part of that stage has already run on another.

:mod:`glide.planentry` decides one step's entry. :mod:`glide.planprompt` owns the
interactive choice.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol, cast

from glide.errors import Fail
from glide.harness.overlay import Overlay
from glide.harness.registry import binary_for, is_harness_available
from glide.jsonio import as_record, maybe_record, read_json, write_json_atomic
from glide.planentry import planned_entry, usable_counts, validate_saved_harnesses

# The plan file, inside the run directory.
PLAN_FILENAME = "harnesses.json"

# Plan format version. Bumped when the entry shape changes incompatibly, so an
# old plan is refused rather than half-understood.
PLAN_VERSION = 1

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


def plan_path(run_dir: Path | None) -> Path | None:
    """Where a run's plan lives.

    Args:
        run_dir: The run directory, or ``None`` when the run has none yet.

    Returns:
        The plan path, or ``None``. A caller driving a run entirely in memory
        keeps its plan in memory and writes nothing.
    """
    return None if run_dir is None else Path(run_dir) / PLAN_FILENAME


def decide_plan(
    run: StepSource,
    *,
    saved: dict[str, Any] | None = None,
    offsets: dict[str, int] | None = None,
    lookup: Callable[[str], str | None],
) -> dict[str, Any]:
    """Build the run's whole harness map from the stage files.

    Nothing is prompted and nothing is written: the caller decides whether to ask
    the operator and when to persist the result.

    Args:
        run: The run to plan for.
        saved: The plan already on disk, whose steps win wherever they hold.
        offsets: Rotation offsets for the steps that need a decision.
        lookup: The ``which`` implementation to use.

    Returns:
        The plan.

    Raises:
        Fail: The saved plan's ``steps`` block is present but not a mapping.
    """
    # Fail closed on corrupt saved state: absent steps mean a fresh plan, but a
    # present wrong-shape block must raise rather than silently replan.
    recorded = as_record((saved or {}).get("steps"), "saved plan steps") or {}
    if saved and "harness_overlay" in saved and saved["harness_overlay"] is not True:
        raise Fail("plan: saved harness_overlay must be true when present")
    overlay_plan = (
        run.overlay is not None or (saved or {}).get("harness_overlay") is True
    )
    if overlay_plan:
        validate_saved_harnesses(recorded, run.steps, plan_path(run.run_dir))
    offsets = offsets or {}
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
                _options(run, sid, recorded, lookup, overlay_plan),
                int(offsets.get(sid, 0)),
                recorded.get(sid),
                lookup,
            )
            for sid in run.steps
        },
    }
    if overlay_plan:
        plan["harness_overlay"] = True
    return plan


def _options(
    run: StepSource,
    step_id: str,
    recorded: dict[str, Any],
    lookup: Callable[[str], str | None],
    use_saved: bool,
) -> list[dict[str, Any]]:
    """Keep saved overlay choices while refreshing their live availability."""
    if not use_saved or step_id not in recorded:
        return run.options(step_id, lookup)
    entry = maybe_record(recorded[step_id])
    if entry is None:
        raise Fail(f"plan: saved {step_id} must be an object")
    options = entry.get("options")
    if not isinstance(options, list) or not options:
        raise Fail(f"plan: saved {step_id} options must be a nonempty list")
    saved_path = plan_path(run.run_dir)
    label = f"{saved_path}: saved {step_id}" if saved_path else f"saved {step_id}"
    result: list[dict[str, Any]] = []
    for item in cast("list[object]", options):
        option = maybe_record(item)
        if option is None or not all(
            isinstance(option.get(key), str) for key in ("harness", "display")
        ):
            raise Fail(f"plan: {label} option needs harness and display strings")
        harness = str(option["harness"])
        result.append(
            {
                "harness": harness,
                "display": option["display"],
                "binary": binary_for(harness),
                "available": is_harness_available(harness, lookup),
            }
        )
    if not usable_counts(entry, result):
        raise Fail(f"plan: saved {step_id} counters or harness are unusable")
    return result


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
    plan = decide_plan(run, saved=saved, offsets=offsets, lookup=lookup)
    changed = saved is None or any(
        saved.get(key) != plan.get(key) for key in COMPARED_KEYS
    )
    return plan, changed


def load_plan(run_dir: Path | None) -> dict[str, Any] | None:
    """Read a run's saved plan, failing closed on anything unusable.

    Args:
        run_dir: The run directory, or ``None`` for an in-memory run.

    Returns:
        The saved plan, or ``None`` when there is none.

    Raises:
        Fail: The file exists but is unreadable, unparseable, or the wrong
            version. Replanning instead would switch a stage's model after part
            of that stage already ran.
    """
    path = plan_path(run_dir)
    if path is None:
        return None
    data = read_json(path)
    if data is None:
        return None
    record = maybe_record(data)
    if (
        record is None
        or record.get("version") != PLAN_VERSION
        or not isinstance(record.get("steps"), dict)
    ):
        raise Fail(
            f"plan: {PLAN_FILENAME} has an unusable shape (expected version "
            f"{PLAN_VERSION} and a steps mapping); delete it to replan this run"
        )
    return record


def save_plan(run_dir: Path | None, plan: dict[str, Any]) -> None:
    """Persist a run's plan.

    A write failure fails the run: the plan names the model for every stage, so
    an unsaved plan must not start the job.

    Args:
        run_dir: The run directory, or ``None`` for an in-memory run.
        plan: The plan to write.

    Raises:
        Fail: The run has no directory, or the file could not be written.
    """
    path = plan_path(run_dir)
    if path is None:
        raise Fail("plan: the run has no run directory to save the harness map into")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        write_json_atomic(path, plan)
    except (Fail, OSError) as err:
        raise Fail(f"plan: cannot write {PLAN_FILENAME} ({err})") from err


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
    "save_plan",
]
