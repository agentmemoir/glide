# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The plan file on disk: load it, write it, and tell an owner edit from ours.

The map lives in ``<run_dir>/harnesses.json`` and the driver writes it only
where the rules allow: a new map, an explicit ``--customize-harness``, or a
``--fresh`` decision. Every write also records a sidecar snapshot,
``harnesses.driver.json``, of the same bytes. The snapshot is how the next run
tells an owner edit from the map the driver itself wrote, and how a crash
between the ``--fresh`` archive and the save repairs.

Three rules live here:

* **The start-up race is closed by creation, not by locking.** A new map is
  created with ``O_EXCL``; a process that loses the create re-reads the winner
  instead of replacing it.
* **A present-but-unusable file is retried, then stopped with one line.** An
  editor's unlink-and-write can be caught mid-write; the read retries a bounded
  number of times and then stops with ``fix <path>: <error>``.
* **A missing file on a resume is a stop, not a silent re-decide.** Absence is
  a new run only when no resume state exists.
"""

from __future__ import annotations

import os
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

# The resume state, whose presence makes a missing map a stop rather than a
# new run. Imported lazily from runprep to keep the import graph acyclic.

# Where a terminal retry stages owner-edited bytes: beside the run directory,
# so they survive archive_fresh, which moves the whole run directory.
STAGED_SUFFIX = ".harnesses.staged.json"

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


def staged_path(run_dir: Path) -> Path:
    """Where a terminal retry stages owner-edited bytes, beside the run directory.

    Args:
        run_dir: The run directory about to be archived.

    Returns:
        The staging path.
    """
    return Path(f"{Path(run_dir)}{STAGED_SUFFIX}")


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
        going, and a missing map on a resume is a stop, not a silent
        re-decide.

    Raises:
        Fail: The file exists but is unreadable or unparseable after a bounded
            retry (``fix <path>: <error>``), or has an unusable shape.
            Replanning instead would switch a stage's model after part of that
            stage already ran.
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
        Fail: The file is still present but unusable after the last attempt,
            named as one exact fix line.
    """
    for attempt in range(_READ_ATTEMPTS):
        try:
            return read_json(path)
        except Fail as err:
            if attempt == _READ_ATTEMPTS - 1:
                raise Fail(f"plan: fix {path}: {err}") from None
            time.sleep(_READ_RETRY_PAUSE_S)
    raise AssertionError("unreachable")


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
    if not isinstance(data, dict) or not isinstance(data.get("steps"), dict):
        return None
    return data


def save_plan(run_dir: Path | None, plan: dict[str, Any]) -> None:
    """Persist a run's plan, and snapshot the bytes beside it.

    A write failure fails the run: the plan names the model for every stage, so
    an unsaved plan must not start the job. The sidecar snapshot is best-effort:
    a failed snapshot only costs the next run its owner-edit detection, which
    then keeps the map rather than re-deciding over it.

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

    The ``O_EXCL`` claim is the start-up race guarantee: when two processes
    decide a new map at once, the loser re-reads the winner instead of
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
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    except FileExistsError:
        return False
    except OSError as err:
        raise Fail(f"plan: cannot write {PLAN_FILENAME} ({err})") from err
    os.close(fd)
    save_plan(run_dir, plan)
    return True


def preserve_owner_edit(run_dir: Path | None, fresh: bool) -> bytes | None:
    """Stage an owner-edited map before a ``--fresh`` archive, and return it.

    The map is an owner edit when its bytes differ from the sidecar snapshot of
    the map the driver last wrote — including when no snapshot exists, because
    an unproven map is kept rather than re-decided over. The bytes are staged
    beside the run directory so they survive the archive; a crash between the
    archive and the restore is repaired from the staged copy. An unedited map
    keeps today's re-decide behavior.

    Args:
        run_dir: The run directory, or ``None``.
        fresh: Whether the operator asked to start over.

    Returns:
        The owner-edited bytes to restore into the new run directory, or
        ``None`` when there is nothing to preserve.

    Raises:
        Fail: The bytes could not be staged.
    """
    if not fresh or run_dir is None:
        return None
    path = plan_path(run_dir)
    if path is None:
        return None
    stage = staged_path(run_dir)
    try:
        current = path.read_bytes()
    except OSError:
        current = None
    if current is None:
        try:
            return stage.read_bytes()
        except OSError:
            return None
    snapshot: bytes | None
    driver = driver_path(run_dir)
    try:
        snapshot = driver.read_bytes() if driver is not None else None
    except OSError:
        snapshot = None
    if current == snapshot:
        return None
    try:
        stage.write_bytes(current)
    except OSError as err:
        raise Fail(
            f"plan: cannot stage {PLAN_FILENAME} beside the run directory ({err})"
        ) from err
    return current


def restore_staged_plan(run_dir: Path) -> None:
    """Write the staged owner bytes into the new run directory.

    Args:
        run_dir: The new run directory.

    Raises:
        Fail: The staged bytes could not be read or written.
    """
    stage = staged_path(run_dir)
    path = plan_path(run_dir)
    if path is None:
        raise Fail("plan: the run has no run directory to restore the harness map into")
    try:
        path.write_bytes(stage.read_bytes())
        stage.unlink()
    except OSError as err:
        raise Fail(f"plan: cannot restore {PLAN_FILENAME} ({err})") from err


__all__ = [
    "DRIVER_FILENAME",
    "PLAN_FILENAME",
    "PLAN_VERSION",
    "checked_plan",
    "create_plan",
    "driver_path",
    "load_driver_plan",
    "load_plan",
    "plan_path",
    "preserve_owner_edit",
    "restore_staged_plan",
    "save_plan",
    "snapshot_plan",
    "staged_path",
]
