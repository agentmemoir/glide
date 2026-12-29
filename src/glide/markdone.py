# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Operator recovery: recording a step whose work finished but never signalled.

The failure this exists for is specific and has happened: an agent completed its
work, summarised in chat, and never wrote the final-line signal to its run log. The
engine's auto-exit never fired, the step never routed, and the run sat there
looking like a stuck agent.

The recovery appends the operator's signal to the step's run log, then records the
completion through the *same* journal the router uses, and advances the resume
state to the routed target. No harness is invoked, and **no rotation slot is
consumed**, because no new invocation happened — consuming one here would shift
every later run's model for work that was already done. The durable counters are
max-merged with the resume snapshot rather than replaced by it, so a recovery can
never rewind rotation and re-pick a model an earlier run already used.

Two refusals keep the override honest. The appended signal must actually parse
from the log, and a step at its round cap is refused unless the operator passes
``--force``: the cap exists to stop an unbounded loop, and "the work really is
finished" is an operator judgement, not something to assume.
"""

from __future__ import annotations

import errno
import hashlib
import time
from pathlib import Path
from typing import Any

from glide.authority import read_task_file, task_files
from glide.commit import (
    KIND_ADVANCE,
    KIND_TERMINAL,
    check_resume_fields,
    resume_outputs,
)
from glide.dominate import require_predecessors
from glide.errors import Fail, UnusableFile
from glide.examine import exists, is_file
from glide.jsonio import maybe_record, read_json, require_mapping
from glide.ledger import verify_ledger
from glide.nofollow import nofollow
from glide.routedecide import loop_route, route_target, skip_target
from glide.routelog import commit, transcript_row
from glide.runlog import latest_run_log, log_text
from glide.signals import clean_line, find_signal, is_blocked, signal_head

RESUME_FILENAME = "resume.json"


def mark_done(
    run: Any,
    step_id: str,
    signal: str,
    *,
    force: bool = False,
    via: str | None = None,
    repaired_at: str | None = None,
) -> dict[str, Any]:
    """Record a finished-but-unsignalled step and advance past it.

    Args:
        run: The run to advance.
        step_id: The step that actually finished.
        signal: The signal the agent meant to write.
        force: Allow advancing past a ``max_rounds`` loop cap.
        via: Override the recorded provenance, for an automatic repair.
        repaired_at: When an automatic repair got here. It routes as the loop does.

    Returns:
        The run's result: an advance, or the terminal state it reached.

    Raises:
        Fail: The step is unknown, the signal is empty or matches no edge, there is
            no run log or resume state, the task file cannot be read, the appended
            signal does not parse, a step before it has no completion record, or
            the step is at its round cap.
    """
    if step_id not in run.steps:
        raise Fail(f"--mark-done {step_id!r} resolves to no step")
    step = run.steps[step_id]
    line = (signal or "").strip()
    if not line:
        raise Fail("--mark-done needs a non-empty signal")
    target = route_target(step, line)
    blocked = is_blocked(signal_head(line))

    log_path = latest_run_log(run.run_dir, step_id)
    if log_path is None:
        raise Fail(f"--mark-done: no run log for step {step_id}")
    resumed = _load_resume(run, step_id)
    run.outputs = resume_outputs(run.run_dir, resumed)
    run.visits = dict(resumed.get("visits", {}))
    visit = run.visits.get(step_id)
    exempt = {"step": step_id, "visit": visit}
    if visit is not None and resumed.get("rerun_visit") == exempt:
        run.rerun_step = step_id  # A blocked signal must not end its cap exemption.
    run.merge_rotation(resumed, recovered_step=step_id)
    run.prev_step = resumed.get("prev_step")
    verify_ledger(run, run.outputs, step_id, may_unpin=step_id)
    require_predecessors(run, step_id, "--mark-done")

    when = list(step["when"]) if "when" in step else None
    task_path = _task_path(run, step_id, log_path)
    if exists(task_path, "--mark-done: task file"):
        read_task_file(task_path, step_id)  # A later step may bind this text.
    append_signal(log_path, line)
    text = log_text(log_path.read_bytes())
    if find_signal(text, when) != clean_line(line):
        raise Fail(
            f"--mark-done: appended signal is not parseable from {log_path}; "
            "refusing to advance"
        )
    if repaired_at is not None:
        target = loop_route(run, step_id, step, line)
    else:
        if not blocked and target is not None:
            target = skip_target(run, step_id, step, {}) or target
        _check_round_cap(run, step_id, step, target, force=force, blocked=blocked)
    routed = "blocked" if blocked else str(target)
    run.hook("post_step", step=step_id, signal=line, routed_to=routed)

    # The harness that did the work is the one the saved map names for this step.
    # There is no rotation fallback: an unreadable map is held from the last
    # good entry, and a ledger row must never name a harness nobody chose.
    plan = maybe_record(run.plan)
    steps = maybe_record(plan.get("steps")) if plan is not None else None
    entry = maybe_record(steps.get(step_id)) if steps is not None else None
    harness: Any = entry.get("harness") if entry is not None else None
    if not isinstance(harness, str) or not harness:
        raise Fail(f"--mark-done: no saved harness entry for step {step_id!r}")
    agent = run.display_name(step_id, harness)
    run.outputs[step_id] = text
    transcript = list(resumed.get("transcript", []))
    events = list(resumed.get("events", []))
    transcript.append(transcript_row(step_id, harness, agent, line))
    events.append(
        _event(run, step_id, harness, agent, line, log_path, task_path, routed, via)
    )
    terminal = target in run.pipe.ends
    if blocked or terminal:
        commit(
            run,
            step_id,
            line,
            harness,
            task_path,
            text,
            via=via or ("blocked" if blocked else "end"),
            routed_to="blocked" if blocked else str(target),
            next_count=run.harness_use.get(step_id, 0),
            kind=KIND_TERMINAL,
            transcript=transcript,
            events=events,
            current_on_resume=step_id,
            terminal_state="blocked" if blocked else str(target),
            repaired_at=repaired_at,
        )
        return {
            "run_id": run.run_id,
            "state": "blocked" if blocked else str(target),
            "transcript": transcript,
            "events": events,
            "hooks": run.hook_records(),
        }
    commit(
        run,
        step_id,
        line,
        harness,
        task_path,
        text,
        via=via or "mark-done",
        routed_to=str(target),
        next_count=run.harness_use.get(step_id, 0),
        kind=KIND_ADVANCE,
        transcript=transcript,
        events=events,
        current_on_resume=str(target),
        target=str(target),
        repaired_at=repaired_at,
    )
    return {
        "run_id": run.run_id,
        "state": "advanced",
        "advanced_to": str(target),
        "transcript": transcript,
        "events": events,
        "hooks": run.hook_records(),
    }


def append_signal(log_path: Path, line: str) -> None:
    """End a run log with a signal, on a line of its own.

    A log whose last line lacks a newline would otherwise glue the signal onto it,
    producing one line that matches nothing — not even the signal just written.

    Args:
        log_path: The step's run log.
        line: The signal line.

    Raises:
        Fail: The log cannot be opened, for example because it is a symbolic link.
    """
    try:
        raw = log_path.read_bytes()
        if (log_text(raw).strip().splitlines() or [""])[-1].strip() == line:
            return
        start = "\n" if raw and not raw.endswith(b"\n") else ""
        with open(log_path, "a", opener=nofollow) as handle:
            handle.write(f"{start}{line}\n")
    except OSError as err:
        kind = UnusableFile if err.errno == errno.ELOOP else Fail
        raise kind(f"--mark-done: cannot append to {log_path} ({err})") from err


def _load_resume(run: Any, step_id: str) -> dict[str, Any]:
    """Read the resume state and check it is at the step being recovered.

    Args:
        run: The run being advanced.
        step_id: The step the operator says finished.

    Returns:
        The resume snapshot.

    Raises:
        Fail: There is no resume state, it is unusable, or it is at another step.
    """
    path = Path(run.run_dir) / RESUME_FILENAME
    if not is_file(path, "--mark-done: resume state"):
        raise Fail(f"--mark-done: no resume state at {path}")
    resumed = require_mapping(
        read_json(path), "resume.json", f"resume.json is not a mapping: {path}"
    )
    if resumed.get("current") != step_id:
        raise Fail(
            f"--mark-done: resume is at {resumed.get('current')!r}, not {step_id!r}"
        )
    check_resume_fields(resumed, "resume.json", path)
    return resumed


def _check_round_cap(
    run: Any,
    step_id: str,
    step: dict[str, Any],
    target: str | None,
    *,
    force: bool,
    blocked: bool,
) -> None:
    """Refuse a recovery that would step past a step's round cap.

    Args:
        run: The run being advanced.
        step_id: The step being recovered.
        step: Its definition.
        target: Where it would route.
        force: The operator's explicit override.
        blocked: Whether the signal ends the run as blocked.

    Raises:
        Fail: The step is at its cap and ``force`` was not given.
    """
    cap = run.pipe.rounds_for(step_id)
    if force or blocked or target is None or target in run.pipe.ends:
        return
    if target not in run.visits or run.visits.get(step_id, 0) < cap:
        return
    raise Fail(
        f"--mark-done: step {step_id} is at max_rounds ({cap}); "
        f"routing to {target} would end as "
        f"{step.get('on_exhausted', 'config_error')}. Add --force to override."
    )


def _task_path(run: Any, step_id: str, log_path: Path) -> Path:
    """Return the task file a recovered step's ledger entry should name.

    Args:
        run: The run being advanced.
        step_id: The step being recovered.
        log_path: The step's run log.

    Returns:
        The newest task file, or the log's markdown path when the step has none.
    """
    names = task_files(run.run_dir, step_id)
    return run.run_dir / names[-1] if names else log_path.with_suffix(".md")


def _event(
    run: Any,
    step_id: str,
    harness: str,
    agent: str,
    line: str,
    log_path: Path,
    task_path: Path,
    routed_to: str,
    via: str | None,
) -> dict[str, Any]:
    """Build the run event for a recovered step.

    Args:
        run: The run being advanced.
        step_id: The step being recovered.
        harness: The harness id.
        agent: Its display name.
        line: The signal line.
        log_path: The step's run log.
        task_path: The task file the ledger will name.
        routed_to: Where the step routed; ``--from-step`` finds predecessors by it.
        via: The recorded provenance, when it is not ``--mark-done``.

    Returns:
        The event, marked with its provenance so the record shows the completion
        was a recovery rather than a harness signal.
    """
    prompt, duration = "", 0.0
    try:
        prompt = task_path.read_text()
        duration = round(log_path.stat().st_mtime - task_path.stat().st_mtime, 3)
    except OSError:
        pass
    return {
        "step": step_id,
        "harness": harness,
        "agent": agent,
        "task_file": str(task_path),
        "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest(),
        "duration_s": duration,
        "visits": run.visits.get(step_id, 0),
        "signal": line,
        "via": via or "mark-done",
        "routed_to": routed_to,
        "recovered_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }


__all__ = [
    "RESUME_FILENAME",
    "append_signal",
    "mark_done",
    "route_target",
]
