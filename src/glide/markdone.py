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

import hashlib
import json
import time
from pathlib import Path
from typing import Any

from glide.commit import KIND_ADVANCE, KIND_TERMINAL
from glide.errors import Fail
from glide.jsonio import require_mapping
from glide.ledger import verify_ledger
from glide.routedecide import skip_target
from glide.routelog import commit, transcript_row, write_resume
from glide.runlog import latest_run_log, log_text
from glide.signals import END_TOKENS, find_signal, is_blocked, match_signal, signal_head

# The resume state file.
RESUME_FILENAME = "resume.json"


def mark_done(
    run: Any, step_id: str, signal: str, *, force: bool = False
) -> dict[str, Any]:
    """Record a finished-but-unsignalled step and advance past it.

    Args:
        run: The run to advance.
        step_id: The step that actually finished.
        signal: The signal the agent meant to write.
        force: Allow advancing past a ``max_rounds`` loop cap.

    Returns:
        The run's result: an advance, or the terminal state it reached.

    Raises:
        Fail: The step is unknown, the signal is empty or matches no edge, there is
            no run log or resume state, the appended signal does not parse, a
            required artifact is missing, or the step is at its round cap.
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
    run.outputs = dict(resumed.get("outputs", {}))
    run.visits = dict(resumed.get("visits", {}))
    run.merge_rotation(resumed)
    run.prev_step = resumed.get("prev_step")
    verify_ledger(run, run.outputs, step_id)

    append_signal(log_path, line)
    text = log_text(log_path.read_bytes())
    if find_signal(text, list(step["when"]) if "when" in step else None) is None:
        raise Fail(
            f"--mark-done: appended signal is not parseable from {log_path}; "
            "refusing to advance"
        )
    if not blocked and target is not None:
        target = skip_target(run, step_id, step, {}) or target
    _check_round_cap(run, step_id, step, target, force=force, blocked=blocked)

    # The harness that did the work is the one planned before this step's
    # invocation, so the plan is the authority here too.
    harness = run.harness_for(step_id)
    agent = run.display_name(step_id, harness)
    run.outputs[step_id] = text
    task_path = _task_path(run, step_id, log_path)
    transcript = list(resumed.get("transcript", []))
    events = list(resumed.get("events", []))
    transcript.append(transcript_row(step_id, harness, agent, line))
    events.append(_event(run, step_id, harness, agent, line, log_path, task_path))
    terminal = target in run.pipe.ends
    if blocked or terminal:
        commit(
            run,
            step_id,
            line,
            harness,
            task_path,
            text,
            via="blocked" if blocked else "end",
            routed_to="blocked" if blocked else str(target),
            next_count=run.harness_use.get(step_id, 0),
            kind=KIND_TERMINAL,
            transcript=transcript,
            events=events,
            current_on_resume=step_id,
            terminal_state="blocked" if blocked else str(target),
        )
        if not blocked:
            write_resume(run, step_id, transcript, events)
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
        via="mark-done",
        routed_to=str(target),
        next_count=run.harness_use.get(step_id, 0),
        kind=KIND_ADVANCE,
        transcript=transcript,
        events=events,
        current_on_resume=str(target),
        target=str(target),
    )
    return {
        "run_id": run.run_id,
        "state": "advanced",
        "advanced_to": str(target),
        "transcript": transcript,
        "events": events,
        "hooks": run.hook_records(),
    }


def route_target(step: dict[str, Any], line: str) -> str | None:
    """Work out where the operator's signal would have routed.

    Args:
        step: The step's definition.
        line: The signal line.

    Returns:
        The target, or ``None`` for a blocked signal.

    Raises:
        Fail: The signal matches none of the step's edges, and is not a terminal
            token. Recovering with a signal the pipeline never declared would
            advance the run on an invented route.
    """
    head = signal_head(line)
    if is_blocked(head):
        return None
    if "when" in step:
        key = match_signal(line, step["when"])
        if key is None:
            raise Fail(
                f"--mark-done: signal {line!r} matches none of {sorted(step['when'])}"
            )
        return str(step["when"][key])
    if not head.endswith(END_TOKENS):
        raise Fail(
            f"--mark-done: signal {line!r} is not a DONE/APPROVED/REJECTED signal"
        )
    return str(step["end"])


def append_signal(log_path: Path, line: str) -> None:
    """Append a signal to a run log, on a line of its own.

    A log whose last line lacks a newline would otherwise glue the signal onto it,
    producing one line that matches nothing — not even the signal just written.

    Args:
        log_path: The step's run log.
        line: The signal line.

    Returns:
        Nothing.
    """
    with log_path.open("a+") as handle:
        handle.seek(0, 2)
        if handle.tell() > 0:
            handle.seek(handle.tell() - 1)
            if handle.read(1) != "\n":
                handle.write("\n")
        handle.write(line + "\n")


def _load_resume(run: Any, step_id: str) -> dict[str, Any]:
    """Read the resume state and check it is at the step being recovered.

    Args:
        run: The run being advanced.
        step_id: The step the operator says finished.

    Returns:
        The resume snapshot.

    Raises:
        Fail: There is no resume state, it does not parse, or it is at a different
            step. Recovering a step the run is not actually at would advance from
            the wrong place.
    """
    path = Path(run.run_dir) / RESUME_FILENAME
    if not path.is_file():
        raise Fail(f"--mark-done: no resume state at {path}")
    try:
        decoded: object = json.loads(path.read_text())
    except ValueError as err:
        raise Fail(f"resume.json does not parse ({err})") from err
    resumed = require_mapping(
        decoded, "resume.json", f"resume.json is not a mapping: {path}"
    )
    if resumed.get("current") != step_id:
        raise Fail(
            f"--mark-done: resume is at {resumed.get('current')!r}, not {step_id!r}"
        )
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
    if force or blocked or target is None or "max_rounds" not in step:
        return
    if target in run.pipe.ends or target not in run.visits:
        return
    if run.visits.get(step_id, 0) < step["max_rounds"]:
        return
    raise Fail(
        f"--mark-done: step {step_id} is at max_rounds ({step['max_rounds']}); "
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
        The newest task file, or the log path with a markdown suffix when the step
        has none.
    """
    from glide.authority import task_files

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

    Returns:
        The event, marked ``via: mark-done`` so the record shows the completion
        was an operator recovery rather than a harness signal.
    """
    prompt = ""
    duration = 0.0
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
        "via": "mark-done",
        "recovered_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }


__all__ = [
    "RESUME_FILENAME",
    "append_signal",
    "mark_done",
    "route_target",
]
