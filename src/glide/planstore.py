# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The plan file on disk: load it, write it, and tell an owner edit from ours.

The map lives in ``<run_dir>/harnesses.json`` and the driver writes it only
where the rules allow: a new map, an explicit ``--customize-harness``, or a
``--fresh`` decision. Every write also records a sidecar snapshot,
``harnesses.driver.json``, of the same bytes, which is how the next run tells
an owner edit from the driver's own map and how a crash between the ``--fresh``
archive and the save repairs.

Three rules live here: the start-up race is closed by linking a complete new map
into place, and the loser re-reads the winner; a present-but-unusable file is
retried a bounded number of times, then stopped with one line; and a missing
file on a resume is a stop, not a silent re-decide.
"""

from __future__ import annotations

import contextlib
import os
import secrets
import time
from pathlib import Path
from typing import Any

from glide.cliparse import note
from glide.errors import Fail
from glide.jsonio import maybe_record, read_json, write_json_atomic

# The plan file, inside the run directory.
PLAN_FILENAME = "harnesses.json"

# The sidecar snapshot of the bytes the driver last wrote, beside the plan.
DRIVER_FILENAME = "harnesses.driver.json"

# Plan format version. Bumped when the entry shape changes incompatibly, so an
# old plan is refused rather than half-understood.
PLAN_VERSION = 1

# How often a present-but-unusable plan file is read before stopping.
_READ_ATTEMPTS = 3

# The pause between read attempts, for an editor caught mid-write.
_READ_RETRY_PAUSE_S = 0.05


def plan_path(run_dir: Path | None) -> Path | None:
    """Where a run's plan lives.

    Args:
        run_dir: The run directory, or ``None`` when the run has none yet.

    Returns:
        The plan path, or ``None``. A caller driving a run entirely in memory
        keeps its plan in memory and writes nothing.
    """
    return None if run_dir is None else Path(run_dir) / PLAN_FILENAME


def driver_path(run_dir: Path | None) -> Path | None:
    """Where the driver's sidecar snapshot of the plan lives.

    Args:
        run_dir: The run directory, or ``None``.

    Returns:
        The snapshot path, or ``None``.
    """
    return None if run_dir is None else Path(run_dir) / DRIVER_FILENAME


def checked_plan(data: object, path: Path) -> dict[str, Any]:
    """Narrow a decoded plan record, refusing an unusable shape with one line.

    Args:
        data: The decoded JSON value.
        path: The plan file the value came from, for the message.

    Returns:
        The record.

    Raises:
        Fail: The record is not a mapping, or its version or ``steps`` block is
            wrong. ``--replan`` is the documented way to re-decide.
    """
    record = maybe_record(data)
    if (
        record is None
        or record.get("version") != PLAN_VERSION
        or not isinstance(record.get("steps"), dict)
    ):
        raise Fail(
            f"plan: fix {path}: expected version {PLAN_VERSION} and a steps "
            "mapping; add --replan to re-decide"
        )
    return record


def load_plan(run_dir: Path | None) -> dict[str, Any] | None:
    """Read a run's saved plan, failing closed on anything unusable.

    Args:
        run_dir: The run directory, or ``None`` for an in-memory run.

    Returns:
        The saved plan, or ``None`` when there is none. A caller that is
        resuming checks the absence itself: only it knows whether the run was
        going, and a missing map on a resume is a stop, not a silent re-decide.

    Raises:
        Fail: Present but unreadable or unparseable after a bounded retry, or
            an unusable shape. Replanning instead would switch a stage's model
            after part of that stage already ran.
    """
    path = plan_path(run_dir)
    if path is None:
        return None
    data = _read_with_retry(path)
    if data is None:
        return None
    return checked_plan(data, path)


def _read_with_retry(path: Path) -> object | None:
    """Read the plan file, retrying a bounded number of times.

    Args:
        path: The plan file.

    Returns:
        The decoded value, or ``None`` when the file is absent.

    Raises:
        Fail: Still present but unusable after the last attempt, named as one
            exact fix line.
    """
    for attempt in range(_READ_ATTEMPTS):
        try:
            return read_json(path)
        except Fail as err:
            if attempt == _READ_ATTEMPTS - 1:
                raise Fail(f"plan: fix {path}: {err}") from None
            time.sleep(_READ_RETRY_PAUSE_S)
    raise AssertionError("unreachable")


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


def load_driver_plan(run_dir: Path | None) -> dict[str, Any] | None:
    """Read the sidecar snapshot of the map the driver last wrote, best-effort.

    The snapshot is evidence, not authority: it is consulted to hold the last
    good harness when a saved id turns out not to be a known id. A missing or
    broken snapshot only costs that hold, so it never stops a run.

    Args:
        run_dir: The run directory, or ``None``.

    Returns:
        The snapshot record, or ``None`` when there is none or it is unusable.
    """
    path = driver_path(run_dir)
    if path is None:
        return None
    try:
        data = read_json(path)
    except Fail:
        return None
    record = maybe_record(data)
    if record is None or not isinstance(record.get("steps"), dict):
        return None
    return record


def save_plan(run_dir: Path | None, plan: dict[str, Any]) -> None:
    """Persist a run's plan, and snapshot the bytes beside it.

    A write failure fails the run: the plan names the model for every stage, so
    an unsaved plan must not start the job. The sidecar is written after the
    map and is best-effort: a crash between the two leaves the snapshot
    describing the older map, which fails toward keeping on the next
    ``--fresh`` — the safe direction, accepted explicitly.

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
    snapshot_plan(driver_path(run_dir), plan)


def snapshot_plan(path: Path | None, plan: dict[str, Any]) -> None:
    """Write the sidecar snapshot of the bytes the driver wrote.

    Args:
        path: The snapshot path, or ``None`` for an in-memory run.
        plan: The plan that was written.
    """
    if path is None:
        return
    try:
        write_json_atomic(path, plan)
    except (Fail, OSError) as err:
        note(f"plan: cannot write {DRIVER_FILENAME} ({err})")


def create_plan(run_dir: Path | None, plan: dict[str, Any]) -> bool:
    """Create a new plan file only when none exists, and report who won.

    The map is written whole under a scratch name and then linked into place, so
    a crash never leaves the plan file present and incomplete. The link fails
    when the plan exists, which is the start-up race guarantee: when two
    processes decide a new map at once, the loser re-reads the winner instead of
    replacing it.

    Args:
        run_dir: The run directory, or ``None`` for an in-memory run.
        plan: The plan to write.

    Returns:
        Whether this process created the map.

    Raises:
        Fail: The run has no directory, or the file could not be written.
    """
    path = plan_path(run_dir)
    if path is None:
        raise Fail("plan: the run has no run directory to save the harness map into")
    staged = path.with_name(f".{path.name}.{secrets.token_hex(6)}.new")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        write_json_atomic(staged, plan)
        if not _claim(staged, path):
            return False
    except (Fail, OSError) as err:
        raise Fail(f"plan: cannot write {PLAN_FILENAME} ({err})") from err
    finally:
        with contextlib.suppress(OSError):
            staged.unlink()
    # The snapshot write also syncs the directory, which makes the link durable.
    snapshot_plan(driver_path(run_dir), plan)
    return True


def _claim(staged: Path, path: Path) -> bool:
    """Give a complete staged file the plan's name, unless the name is taken.

    Args:
        staged: The written and synced file.
        path: The plan file.

    Returns:
        Whether the staged file became the plan.

    Raises:
        OSError: The file could not be put in place.
    """
    try:
        os.link(staged, path)
    except FileExistsError:
        return False
    except OSError:
        # A filesystem without hard links. The run lock keeps every other glide
        # process out of this directory, so check-then-replace is enough here.
        if os.path.lexists(path):
            return False
        staged.replace(path)
    return True


__all__ = [
    "hold_saved_plan",
    "DRIVER_FILENAME",
    "PLAN_FILENAME",
    "PLAN_VERSION",
    "checked_plan",
    "create_plan",
    "driver_path",
    "load_driver_plan",
    "load_plan",
    "plan_path",
    "save_plan",
    "saved_harness",
    "snapshot_plan",
]


def hold_saved_plan(run: Any) -> None:
    """Hold the saved harness map on a run, so a resume reads its display names.

    A ledger entry names its agent by the display name the saved map gives the
    harness. The map is decided after the resume check, so it is read here. An
    unreadable map is left to the repair paths, which run after the check.

    Args:
        run: The run being continued.
    """
    if run.plan is not None:
        return
    try:
        saved = load_plan(run.run_dir)
    except Fail:
        return
    if saved is not None:
        run.plan = saved
