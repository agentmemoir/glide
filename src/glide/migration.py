# Copyright 2026 Agent Memoir Developers (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Backfilling a ledger that predates attempt authority.

Older ledgers recorded *that* a step completed but not *which attempt* did. This
module derives that, and refuses to when the history does not determine it.

Only two histories are deterministic: the recorded visit count names a task
file that exists, or exactly one candidate exists. Everything else fails closed
with the exact recovery command, because guessing which attempt completed is the
one error the ledger exists to prevent — and a wrong guess is worse than no
answer, since it looks authoritative.

Persistence is explicit. A read-only context — a dry-run preview, an audit — must
never mutate run state, so only a live resume and an explicit ``--migrate-ledger``
pass write anything back.
"""

from __future__ import annotations

import contextlib
from pathlib import Path
from typing import Any

from glide.authority import LEDGER_FILENAME, task_files
from glide.errors import Fail
from glide.jsonio import (
    maybe_record,
    nested_record,
    require_names,
    sha_file,
    write_json_atomic,
)

# The report an audit or a migration writes beside the ledger.
REPORT_FILENAME = "migration-report.json"


def migrate_legacy_entry(
    run_dir: Path,
    step_id: str,
    ledger: dict[str, Any],
    entry: dict[str, Any],
    *,
    persist: bool = False,
) -> dict[str, Any]:
    """Backfill the authority fields on a pre-authority ledger entry.

    Args:
        run_dir: The run directory.
        step_id: The step whose entry needs migrating.
        ledger: The whole ledger, mutated in memory when a migration is derived.
        entry: The entry to migrate.
        persist: Write the migrated ledger back to disk.

    Returns:
        The migrated entry.

    Raises:
        Fail: No candidate exists, or the history is ambiguous.
    """
    candidates = task_files(run_dir, step_id)
    if not candidates:
        raise Fail(
            f"ledger entry for {step_id!r} has no task file and no task "
            f"candidates exist; recover with --mark-done {step_id} SIGNAL or "
            "re-run the step"
        )
    chosen = deterministic_candidate(step_id, entry, candidates)
    if chosen is None:
        raise Fail(
            f"ledger entry for {step_id!r} is ambiguous: {len(candidates)} task "
            f"candidates {candidates}; run with --migrate-ledger to review, or "
            f"recover with --mark-done {step_id} SIGNAL"
        )
    migrated = dict(entry)
    migrated["task_file"] = chosen
    migrated["task_sha256"] = sha_file(Path(run_dir) / chosen)
    migrated["authoritative"] = True
    migrated["migrated_legacy"] = True
    if not migrated.get("agent") and isinstance(migrated.get("harness"), str):
        # Attribution is best-effort here: a migration must never fail over a
        # display name it cannot prove, and the raw id is the honest fallback.
        with contextlib.suppress(Exception):
            migrated["agent"] = str(migrated["harness"])
    migrated.setdefault(
        "superseded_task_files", [name for name in candidates if name != chosen]
    )
    ledger["steps"][step_id] = migrated
    if persist:
        write_json_atomic(Path(run_dir) / LEDGER_FILENAME, ledger)
    return migrated


def deterministic_candidate(
    step_id: str, entry: dict[str, Any], candidates: list[str]
) -> str | None:
    """Pick the one task file a legacy entry must have meant.

    Args:
        step_id: The step being migrated.
        entry: The legacy ledger entry.
        candidates: The step's task-file names, oldest attempt first.

    Returns:
        The chosen name, or ``None`` when the history is ambiguous.
    """
    visits = entry.get("visits")
    if isinstance(visits, int) and not isinstance(visits, bool) and visits >= 1:
        wanted = f"{step_id}-task-r{visits}.md"
        if wanted in candidates:
            return wanted
    if len(candidates) == 1:
        return candidates[0]
    return None


def audit(run_dir: Path) -> dict[str, Any]:
    """Report every ledger entry's authority state, changing nothing.

    Args:
        run_dir: The run directory.

    Returns:
        A report with ``migrated`` (what would be backfilled, and by which file),
        ``already_authoritative``, ``ambiguous`` (with the recovery command),
        and ``errors``.
    """
    from glide.authority import load_ledger

    report: dict[str, Any] = {
        "run_dir": str(run_dir),
        "migrated": [],
        "already_authoritative": [],
        "ambiguous": [],
        "errors": [],
    }
    try:
        ledger = load_ledger(run_dir)
    except Fail as err:
        report["errors"].append(str(err))
        return report
    if ledger is None:
        report["errors"].append(f"no {LEDGER_FILENAME} in run directory")
        return report

    try:
        order = require_names(
            ledger.get("order", []),
            "ledger order",
            "ledger order is not a list of step ids",
        )
    except Fail as err:
        report["errors"].append(str(err))
        return report
    try:
        steps_map = nested_record(ledger, "steps", "ledger steps")
    except Fail as err:
        report["errors"].append(str(err))
        return report
    for sid in order:
        entry = maybe_record(steps_map.get(sid))
        if entry is None:
            report["errors"].append(f"{sid}: entry is not an object")
            continue
        if _is_authoritative(entry):
            report["already_authoritative"].append(sid)
            continue
        candidates = task_files(run_dir, sid)
        if not candidates:
            report["errors"].append(f"{sid}: no task candidates exist")
            continue
        chosen = deterministic_candidate(sid, entry, candidates)
        if chosen is None:
            report["ambiguous"].append(
                {
                    "step": sid,
                    "candidates": candidates,
                    "detail": f"{len(candidates)} task candidates",
                    "recovery": f"--mark-done {sid} SIGNAL",
                }
            )
            continue
        report["migrated"].append({"step": sid, "would_backfill": chosen})
    return report


def migrate(run_dir: Path) -> dict[str, Any]:
    """Backfill every deterministic entry and write a report.

    Args:
        run_dir: The run directory.

    Returns:
        The audit report, with ``migrated`` now naming what was actually
        backfilled, plus a ``report_path`` when a report was written.
    """
    from glide.authority import load_ledger

    report = audit(run_dir)
    written: list[str] = []
    for item in report["migrated"]:
        sid = str(item["step"])
        try:
            # Re-read per step so a failure part-way leaves the earlier
            # migrations durable instead of rolling the whole pass back.
            fresh = load_ledger(run_dir)
            if fresh is None:
                continue
            steps = nested_record(fresh, "steps", "ledger steps")
            raw_entry = steps.get(sid)
            entry = maybe_record(raw_entry)
            if entry is None:
                raise Fail(f"{sid}: entry is not an object")
            migrate_legacy_entry(run_dir, sid, fresh, entry, persist=True)
            written.append(sid)
        except Fail as err:
            report["errors"].append(f"{sid}: {err}")
    report["migrated"] = written
    if written or report["ambiguous"] or report["errors"]:
        path = Path(run_dir) / REPORT_FILENAME
        from glide.jsonio import write_json_atomic

        write_json_atomic(path, report)
        report["report_path"] = str(path)
    return report


def _is_authoritative(entry: dict[str, Any]) -> bool:
    """Whether a ledger entry already carries the authority fields.

    Args:
        entry: The ledger entry.

    Returns:
        Whether the entry needs no migration.
    """
    return (
        entry.get("authoritative") is True
        and isinstance(entry.get("task_file"), str)
        and isinstance(entry.get("task_sha256"), str)
    )


__all__ = [
    "REPORT_FILENAME",
    "audit",
    "deterministic_candidate",
    "migrate",
    "migrate_legacy_entry",
]
