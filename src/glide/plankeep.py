# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Keeping an owner's harness map across a ``--fresh`` archive.

Three helpers live here because they share one rule: the owner's edited bytes
are staged beside the run directory, so they survive ``archive_fresh``, which
moves the whole run directory.

* :func:`preserve_owner_edit` stages an owner edit before the archive and
  reports it, so the caller can keep it instead of re-deciding.
* :func:`restore_staged_plan` writes the staged bytes into the new run
  directory.
* :func:`repair_staged_plan` restores the staged copy on a plain resume after
  a crash between the archive and the save, instead of steering the operator
  into ``--replan``, which would discard the edit.

The plan file's own layer lives in :mod:`glide.planstore`.
"""

from __future__ import annotations

from pathlib import Path

from glide.errors import Fail
from glide.examine import is_file
from glide.jsonio import read_json, write_bytes_atomic
from glide.planstore import PLAN_FILENAME, driver_path, plan_path

# Where a terminal retry stages owner-edited bytes: beside the run directory,
# so they survive archive_fresh, which moves the whole run directory.
STAGED_SUFFIX = ".harnesses.staged.json"


def staged_path(run_dir: Path) -> Path:
    """Where a terminal retry stages owner bytes, beside the run directory.

    Args:
        run_dir: The run directory about to be archived.

    Returns:
        The staging path.
    """
    return Path(f"{Path(run_dir)}{STAGED_SUFFIX}")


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
    driver = driver_path(run_dir)
    snapshot: bytes | None = None
    if driver is not None:
        try:
            snapshot = driver.read_bytes()
        except OSError:
            snapshot = None
    if current == snapshot:
        return None
    try:
        write_bytes_atomic(stage, current)
    except OSError as err:
        raise Fail(
            f"plan: cannot stage {PLAN_FILENAME} beside the run directory ({err})"
        ) from err
    return current


def _plan_ok(path: Path) -> bool:
    """Return whether a plan file parses as a JSON record.

    Args:
        path: The plan or staged file.

    Returns:
        ``False`` when the file is missing, unreadable or not a record.
    """
    try:
        read_json(path, absent_ok=False)
    except (OSError, ValueError, Fail):
        return False
    return True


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
        write_bytes_atomic(path, stage.read_bytes())
        stage.unlink()
    except OSError as err:
        raise Fail(f"plan: cannot restore {PLAN_FILENAME} ({err})") from err


def repair_staged_plan(run_dir: Path | None) -> bytes | None:
    """Restore a staged owner copy into the run directory after a crash.

    A crash between the ``--fresh`` archive and the save can leave the run
    directory without a map while the staged copy sits beside it. A plain
    resume finds no map; instead of steering the operator into ``--replan``,
    which would discard the edit, the staged copy is restored into the run
    directory and returned for the keep path.

    Args:
        run_dir: The run directory, or ``None``.

    Returns:
        The restored owner bytes, or ``None`` when there is no staged copy or
        the map already exists.

    Raises:
        Fail: The staged bytes could not be written back.
    """
    if run_dir is None:
        return None
    path = plan_path(run_dir)
    stage = staged_path(run_dir)
    if path is None or (
        is_file(path, "harness plan") and (_plan_ok(path) or not _plan_ok(stage))
    ):
        return None
    try:
        data = stage.read_bytes()
    except OSError:
        return None
    try:
        write_bytes_atomic(path, data)
        stage.unlink()
    except OSError as err:
        raise Fail(f"plan: cannot restore {PLAN_FILENAME} ({err})") from err
    return data


__all__ = [
    "STAGED_SUFFIX",
    "preserve_owner_edit",
    "repair_staged_plan",
    "restore_staged_plan",
    "staged_path",
]
