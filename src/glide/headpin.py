# Copyright 2026 Agent Memoir Developers (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Pinning the commit a completion happened at, and moving that pin deliberately.

Each ledger entry records the repository commit that was checked out when the step
completed. On resume, a commit that has moved invalidates every proof the run
holds — so a legitimate operator action, like merging a baseline, would otherwise
make a resumable run unresumable.

The fix is an explicit re-pin, never a silent one. Re-pinning asserts exactly one
thing: *the recorded commit moved*. It does not re-verify that the old outputs
still describe the new tree, and it never touches an output or artifact hash. The
reason is required and stored, so the ledger always records which operator
decision authorised the move.

The ``head_repin`` key has always existed in the ledger for exactly this audit
trail. Nothing read it: it looked like the mechanism and was only a note.
"""

from __future__ import annotations

import subprocess
import time
from pathlib import Path
from typing import Any

from glide.authority import LEDGER_FILENAME
from glide.errors import Fail
from glide.jsonio import maybe_record, read_json, write_json_atomic

# Best-effort evidence gathering. A run outside a repository simply has no commit
# to pin, and that must not fail a step: the commit is evidence, not a
# precondition for the work.
GIT_TIMEOUT_S = 30


def git_head(repo: Path) -> str | None:
    """Return the repository's current commit, when there is one.

    Args:
        repo: The working directory to ask.

    Returns:
        The commit sha, or ``None`` when the directory is not a repository or the
        answer is unavailable.
    """
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=str(repo),
            capture_output=True,
            text=True,
            timeout=GIT_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout.strip() or None


def repin_head(run: Any, reason: object) -> dict[str, Any]:
    """Re-point every ledger entry's commit at the current commit.

    Every entry is re-pinned to the same commit, because one resume runs against
    one tree.

    Args:
        run: The run to re-pin.
        reason: Why the commit moved. Required, and stored.

    Returns:
        A report naming the ledger path, the new commit, and which steps moved.

    Raises:
        Fail: There is no ledger, the reason is empty, or the commit is
            unreadable.
    """
    run_dir = Path(run.run_dir)
    ledger_path = run_dir / LEDGER_FILENAME
    if not ledger_path.is_file():
        raise Fail("repin: no ledger.json in the run directory")
    if not isinstance(reason, str) or not reason.strip():
        raise Fail("repin: --repin-reason is required and must say why HEAD moved")
    decoded = read_json(ledger_path, absent_ok=False)
    ledger = maybe_record(decoded)
    if ledger is None:
        raise Fail("repin: ledger.json has no steps mapping")
    steps = maybe_record(ledger.get("steps"))
    if not steps:
        raise Fail("repin: ledger.json has no steps mapping")
    head = git_head(run.repo)
    if not head:
        raise Fail("repin: cannot read the current HEAD")
    previous = sorted(
        {
            record["git_head"]
            for raw in steps.values()
            if (record := maybe_record(raw)) is not None and record.get("git_head")
        }
    )
    changed: list[dict[str, Any]] = []
    for sid, raw in steps.items():
        entry = maybe_record(raw)
        if entry is None:
            continue
        was = entry.get("git_head")
        if was != head:
            changed.append({"step": sid, "from": was, "to": head})
        entry["git_head"] = head
    ledger["head_repin"] = {
        "from": previous[0] if len(previous) == 1 else previous,
        "to": head,
        "reason": reason.strip(),
        "rejected_at": time.strftime("%Y-%m-%d"),
        "note": (
            "Written by glide repin-head. verify_ledger compares each step's "
            "git_head to the current commit; this key is the audit record for "
            "that move, not the mechanism."
        ),
    }
    write_json_atomic(ledger_path, ledger)
    return {
        "repin": "ok",
        "run_dir": str(run_dir),
        "git_head": head,
        "steps": sorted(steps),
        "changed": changed,
    }


__all__ = ["GIT_TIMEOUT_S", "git_head", "repin_head"]
