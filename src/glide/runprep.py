# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The preconditions around a run, and the helpers the sequence needs.

Everything here answers one of two questions: *may this run proceed?* and *what
does the operator need to be told before it does?*

The refusals are the interesting half. A finished run refuses to rerun; a resume
target refuses without proven dominators; a hook cannot change an exit code. Each
exists because the alternative is a run that looks like it worked and did not.
"""

from __future__ import annotations

import contextlib
import json
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, cast

from glide.authority import load_ledger
from glide.dominate import predecessor, require_predecessors
from glide.errors import Fail
from glide.examine import is_file
from glide.headpin import GIT_TIMEOUT_S
from glide.hookrun import run_interrupt_hook
from glide.hooks import HookSet
from glide.jsonio import maybe_record, read_json, require_inside, require_mapping
from glide.makedir import make_dir
from glide.nesting import parse_json
from glide.recovery import check_resume_shape
from glide.refusal import RefusedStart
from glide.resumecheck import end_verdict, settled_verdict, verify_resume
from glide.rotation import load_rotation
from glide.run import Run
from glide.rundir import RUN_MARKERS

# The run's terminal marker.
RESULT_FILENAME = "run.json"

# The resume state, deleted on a clean finish.
RESUME_FILENAME = "resume.json"

# A terminal state that still leaves the run resumable.
BLOCKED = "blocked"


class AlreadyFinished(Fail):
    """A run that already reached a terminal state was asked to run again."""


def guard_finished(run: Run, fresh: bool) -> None:
    """Refuse to rerun a run that already finished.

    A blocked run *is* resumable, so it falls through to the resume path. Its
    record stays until the run writes its own outcome, so a refused start keeps it.

    Args:
        run: The run about to start.
        fresh: Whether the operator asked to start over.

    Raises:
        AlreadyFinished: The run already reached a terminal state.
        RefusedStart: The run's terminal marker cannot be read.
    """
    marker = run.run_dir / RESULT_FILENAME
    if fresh or not is_file(marker, "result marker"):
        return
    try:
        decoded = parse_json(marker.read_text())
    except ValueError:
        decoded = None
    except OSError as err:
        raise RefusedStart(
            f"{marker.name} unreadable ({err}); make it readable, or --fresh"
        ) from err
    record = maybe_record(decoded)
    state = record.get("state", "?") if record is not None else "unparseable"
    if state == BLOCKED:
        return
    raise AlreadyFinished(f"run already finished as {state}; --fresh to start over")


def load_resume(run: Run, args: Any) -> dict[str, Any] | None:
    """Load the resume state, when continuing.

    Args:
        run: The run being continued.
        args: The parsed command-line arguments.

    Returns:
        The resume snapshot, or ``None`` for a fresh start.

    Raises:
        Fail: No resume state exists, it does not parse, the resume target has
            unproven dominators, or ``--fresh`` came with a flag that continues.
    """
    from glide.cliparse import note

    path = run.run_dir / RESUME_FILENAME
    want_from = getattr(args, "from_step", None)
    if want_from and want_from not in run.steps:
        raise Fail(f"--from-step {want_from!r} resolves to no step")
    wanted = getattr(args, "resume", False) or want_from
    if getattr(args, "fresh", False):
        if wanted:
            # The archive takes the ledger that proves the steps already run.
            raise Fail("--fresh starts the run over: drop it, or --resume/--from-step")
        return None
    if not (wanted or is_file(path, "resume state")):
        return None
    if not is_file(path, "resume state"):
        raise Fail(f"no resume state at {path} (nothing to continue)")
    decoded = read_json(path, absent_ok=False)
    resumed = require_mapping(
        decoded, "resume.json", f"resume.json is not a mapping: {path}"
    )
    resumed.pop("rerun", None)  # only --from-step names a rerun, never the file
    check_resume_shape(run, resumed, path)
    # Only the resume state's step may differ from its record, and only if it runs.
    current = resumed["current"]
    resumed["may_unpin"] = current if want_from in (None, current) else None
    verify_resume(run, resumed)
    if want_from:
        rebase_on_step(run, resumed, want_from)
    elif resumed["current"] in run.steps:
        require_predecessors(run, resumed["current"], "resume at")
    report = assess(run, resumed["current"])
    report["verdict"] = settled_verdict(run, resumed) or report["verdict"]
    note(json.dumps({"resuming": resumed["current"], **report}))
    return resumed


def rebase_on_step(run: Run, resumed: dict[str, Any], want_from: str) -> None:
    """Point a resume at a chosen step, proving its predecessors completed.

    Args:
        run: The run being continued.
        resumed: The resume snapshot, modified in place.
        want_from: The step to resume at.

    Raises:
        Fail: A dominator predecessor of the target has no completion record.
    """
    require_predecessors(run, want_from, "--from-step")
    ledger = load_ledger(run.run_dir) or {"steps": {}}
    if want_from != resumed.get("current"):
        # The task file and hash describe the step being left, not the one named.
        resumed.pop("task_file", None)
        resumed.pop("task_sha256", None)
    resumed["current"] = want_from
    # Naming a step means running it, even when it already has a completion record.
    resumed["rerun"] = want_from
    resumed["prev_step"] = predecessor(
        run.steps, resumed.get("events", []), ledger["steps"], want_from
    )


def assess(run: Run, step_id: str | None) -> dict[str, Any]:
    """Report whether resuming a step looks worthwhile. Advisory only.

    Args:
        run: The run being continued.
        step_id: The step the run would resume at.

    Returns:
        A verdict plus the evidence behind it. The verdict is advice: whether to
        continue is the operator's call, not the engine's.
    """
    if step_id not in run.steps:
        verdict = "corrupt (step resolves nowhere; start fresh)"
        if step_id in run.pipe.ends:
            verdict = end_verdict(run, str(step_id))
        return {"step": step_id, "verdict": verdict}
    info: dict[str, Any] = {
        "step": step_id,
        "require_file": None,
        "tracked_touched": 0,
        "verdict": "fresh (nothing to continue from; step re-runs cleanly)",
    }
    required = run.steps[step_id].get("require_file")
    if required:
        path = require_inside(run.run_dir, required, "require_file")
        found = is_file(path, "require_file")
        size = path.stat().st_size if found else 0
        info["require_file"] = {"path": str(path), "exists": found, "bytes": size}
    info["tracked_touched"] = touched = touched_files(run.repo)
    require_file = maybe_record(info["require_file"])
    file_bytes = cast("int", require_file.get("bytes", 0)) if require_file else 0
    if require_file and file_bytes > 0:
        info["verdict"] = (
            "resumable (partial artifact present; harness continues from file state)"
        )
    elif touched is None:
        info["verdict"] = "unknown (git could not report the working tree state)"
    elif touched > 0:
        info["verdict"] = (
            f"resumable ({touched} tracked files touched; "
            "harness continues from working tree)"
        )
    return info


def touched_files(repo: Path) -> int | None:
    """Count tracked files with uncommitted changes, best-effort.

    Args:
        repo: The working directory.

    Returns:
        The count, or ``None`` when git fails or does not answer. Evidence is
        advisory, so an unavailable answer must not fail a resume.
    """
    try:
        result = subprocess.run(
            ["git", "status", "--porcelain=v1", "--untracked-files=no"],
            cwd=str(repo),
            capture_output=True,
            text=True,
            timeout=GIT_TIMEOUT_S,
            check=True,
        )
    except Exception:  # noqa: BLE001 - evidence is best-effort
        return None
    return len([line for line in result.stdout.splitlines() if line.strip()])


def archive_fresh(run: Run, fresh: bool) -> None:
    """Archive an existing run directory when starting over.

    Args:
        run: The run being started.
        fresh: Whether the operator asked to start over.
    """
    if not fresh or not run.run_dir.exists():
        return
    from glide.cliparse import note

    # The lock file stays in the run directory. A process that holds it keeps this
    # inode, so moving it would let a second process lock a new file.
    from glide.runlock import LOCK_FILENAME

    backup = Path(f"{run.run_dir}.prev-{int(time.time())}")
    make_dir(backup, exist_ok=False)
    # The markers go last: a stopped archive must stay a directory --fresh accepts.
    for child in sorted(run.run_dir.iterdir(), key=lambda c: c.name in RUN_MARKERS):
        if child.name != LOCK_FILENAME:
            shutil.move(str(child), str(backup / child.name))
    note(json.dumps({"fresh": True, "archived": str(backup)}))


def plan_offsets(run: Run, resumed: dict[str, Any] | None) -> dict[str, int]:
    """Return the rotation offsets a fresh plan decision starts from.

    The durable file and the resume snapshot are max-merged, so a plan decided
    mid-run starts from the slot the run itself would have used.

    Args:
        run: The run being planned.
        resumed: The resume snapshot, when continuing.

    Returns:
        Step id to slots already consumed.
    """
    offsets: dict[str, int] = {}
    if run.persist_rotation and run.rotation_key:
        offsets.update(load_rotation(run.state_dir, run.rotation_key))
    for step_id, count in dict((resumed or {}).get("harness_use", {})).items():
        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            continue
        offsets[step_id] = max(offsets.get(step_id, 0), count)
    return offsets


def write_result(run: Run, outcome: dict[str, Any]) -> None:
    """Write the run's terminal marker.

    The hooks that ran travel inside the result, so the marker records which
    lifecycle points fired — and therefore what a host-local override changed.

    Args:
        run: The run that finished.
        outcome: The run's result.
    """
    from glide.jsonio import write_json_atomic

    write_json_atomic(run.run_dir / RESULT_FILENAME, outcome)


def clear_resume(run: Run) -> None:
    """Delete the resume state, on a finish that left nothing to resume.

    Args:
        run: The run that finished.
    """
    (run.run_dir / RESUME_FILENAME).unlink(missing_ok=True)


def on_interrupt(run: Run) -> None:
    """Run the interrupt hook after a Ctrl-C or a signal, leaving the resume state alone.

    The hook is best-effort: it must not change the exit code. The resume state is
    never touched here, because it is the operator's way back in.

    Args:
        run: The run that was interrupted.

    Returns:
        Nothing.
    """
    try:
        hooks = run.hooks or HookSet()
        record = run_interrupt_hook(hooks, run.hook_context(), cwd=run.repo)
    except Exception:  # noqa: BLE001 - an interrupt hook can never raise out
        return
    run.hook_log.append(record)


def with_suppressed_errors() -> Any:
    """Return a context manager that swallows everything.

    Used only where a failure must not mask the error already on the way out.

    Returns:
        A ``contextlib.suppress(Exception)`` instance.
    """
    return contextlib.suppress(Exception)


__all__ = [
    "BLOCKED",
    "RESULT_FILENAME",
    "RESUME_FILENAME",
    "AlreadyFinished",
    "archive_fresh",
    "assess",
    "clear_resume",
    "guard_finished",
    "load_resume",
    "on_interrupt",
    "plan_offsets",
    "rebase_on_step",
    "touched_files",
    "with_suppressed_errors",
    "write_result",
]
