# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The routing loop: render, invoke, read the signal, route, record.

This is the engine's centre of gravity, and it is written as one flat loop on
purpose. Every routing outcome — an edge, a terminal state, a skip, an exhausted
loop, a blocked signal — goes through the *same* commit journal, so a run cannot
record one kind of completion durably and another only in memory.

Four rules the loop exists to enforce:

* **The rotation slot advances only on acceptance.** The planned index is written
  into the pre-invocation resume state, so a retry reproduces the same harness;
  the accepted invocation then persists the counter past any availability skips.
  A failed, blocked, or interrupted attempt therefore retries the same model.
* **The artifact gate runs before routing.** A signal with no artifact is a
  failed step, not a routed one — except where the step declares
  ``skip_when_empty``, where "nothing to do" is a real answer.
* **Blocked is resumable.** The step's output and visits are saved so the operator
  can fix the blocker and continue. Nothing is consumed.
* **Completion is journaled before it is applied.** Write the pending commit,
  apply ledger, rotation, and resume idempotently, then clear it.
"""

from __future__ import annotations

import secrets
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from glide.authority import NONCE_FOOTER
from glide.commit import KIND_ADVANCE, KIND_TERMINAL
from glide.errors import Fail
from glide.jsonio import sha_file, write_bytes_atomic
from glide.ledger import snapshot_before
from glide.recovery import restore
from glide.render import render_task, resume_frame
from glide.routedecide import decide
from glide.routelog import (
    build_event,
    commit,
    result,
    transcript_row,
    write_resume,
)
from glide.runlog import MIRROR_NOTE
from glide.scratch import open_snapshot_visit
from glide.signals import find_signal, last_line

# Bytes of entropy in a per-invocation nonce. Eight hex characters: enough that a
# mid-run echo of the bare signal word cannot guess it, short enough that an agent
# can copy it without complaint.
NONCE_BYTES = 4

# A hard ceiling on routing decisions. A cycle with no round cap is a pipeline
# bug, and an unbounded loop would spin forever consuming a model budget.
STEP_GUARD = 10_000


def drive(
    run: Any,
    pipe: Any,
    invoke: Callable[..., tuple[str, dict[str, Any]]],
    resumed: dict[str, Any] | None = None,
    *,
    lookup: Callable[[str], str | None] | None = None,
) -> dict[str, Any]:
    """Execute the routing loop to a terminal state.

    Args:
        run: The run to drive.
        pipe: The validated pipeline.
        invoke: Callable launching one harness; returns the log text and an info
            mapping.
        resumed: A resume snapshot, when continuing an earlier attempt.
        lookup: The ``which`` implementation the availability checks use.
            Defaults to the engine's PATH lookup.

    Returns:
        A result carrying the run id, the terminal state, the transcript, the
        event list, and the hooks that ran.

    Raises:
        Fail: Any step fails, is missing its signal, or fails its artifact gate.
        HarnessUnavailable: No harness for the next step is installed. Raised
            before any state is written for that step.
    """
    if run.persist_rotation and not run.rotation_key:
        raise Fail("rotation persistence needs a key; the CLI sets it")
    # Once a live invocation begins, prior-step context must come from the
    # completion ledger rather than a planned rotation slot.
    run.require_authoritative = True
    transcript: list[dict[str, Any]] = []
    events: list[dict[str, Any]] = []
    current = restore(run, pipe, resumed, transcript, events)
    if resumed is not None and "rerun" in resumed:
        run.rerun_step = resumed["rerun"]
    if isinstance(current, dict):
        return current
    # A fresh start with nothing to replay begins at the pipeline's start step.
    current = current if isinstance(current, str) else pipe.start
    # The harness map is decided once for the whole run, before the first
    # invocation, so a step with nothing installed halts before any task, log,
    # ledger, or resume file exists.
    run.ensure_plan(lookup=lookup)
    reframe = resumed is not None and getattr(run, "reframe", True)

    while True:
        if len(events) >= STEP_GUARD:
            raise Fail(f"routing loop exceeded {STEP_GUARD} steps (uncapped cycle?)")
        step = run.steps[current]
        # An owner edit of the map takes effect here, at the step boundary:
        # the entry for this invocation is re-read from the file if it changed.
        run.refresh_plan(current, lookup=lookup)
        harness, skipped, used_index, next_count = run.select_harness(current)
        run.harness_use[current] = used_index
        run.visits[current] = run.visits.get(current, 0) + 1
        started = time.time()
        open_snapshot_visit(run, current)
        snapshot_before(run, current)
        agent = run.display_name(current, harness)
        prompt = render_task(run, current, harness_name=agent)
        # A fresh nonce per invocation, appended to the invoked file. Only a
        # signal line carrying it counts, so a mid-run echo of the bare signal
        # word can neither close the session nor route the pipeline.
        nonce = secrets.token_hex(NONCE_BYTES)
        signed = prompt + NONCE_FOOTER.format(nonce=nonce)
        task_path = write_task(run, current, signed)
        attempt = run.visits[current]
        invoke_path, resume_file = frame_resume(run, current, signed, attempt, reframe)
        reframe = False
        write_resume(
            run,
            current,
            transcript,
            events,
            task_file=task_path,
            task_sha256=sha_file(task_path),
        )
        run.hook("pre_step", step=current, attempt=attempt, harness=harness)
        log_path = task_path.with_suffix(".log")
        output, meta = invoke(
            harness,
            invoke_path,
            log_path,
            when=list(step["when"]) if "when" in step else None,
            nonce=nonce,
            sid=current,
            stage_name=run.stages[current].name,
            skipped=skipped,
            run_dir=run.run_dir,
            repo=run.repo,
        )
        signal, output, via_mirror = read_signal(current, output, step, nonce, meta)
        event = build_event(
            current,
            harness,
            agent,
            task_path,
            prompt,
            started,
            attempt,
            signal,
            skipped,
            resume_file,
            meta,
            via_mirror,
        )
        decision = decide(run, current, step, signal, event)
        if decision.get("blocked"):
            transcript.append(transcript_row(current, harness, agent, signal))
            events.append(event)
            # Blocked is resumable: keep the step's output and visits so the
            # operator can fix the blocker and continue. Nothing is consumed.
            write_resume(run, current, transcript, events)
            return result(run, "blocked", transcript, events)
        run.rerun_step = None
        run.hook(
            "post_step",
            step=current,
            signal=signal,
            routed_to=str(event["routed_to"]),
        )
        transcript.append(transcript_row(current, harness, agent, signal))
        events.append(event)
        terminal = bool(decision.get("terminal"))
        commit(
            run,
            current,
            signal,
            harness,
            task_path,
            output,
            via=decision["via"],
            routed_to=str(event.get("routed_to", decision.get("target", ""))),
            next_count=next_count,
            kind=KIND_TERMINAL if terminal else KIND_ADVANCE,
            transcript=transcript,
            events=events,
            current_on_resume=current if terminal else str(decision["target"]),
            target=None if terminal else str(decision["target"]),
            terminal_state=decision.get("state"),
        )
        if terminal:
            return result(run, str(decision["state"]), transcript, events)
        run.prev_step, current = current, str(decision["target"])
        if current in pipe.ends:
            return result(run, current, transcript, events)


def frame_resume(
    run: Any, step_id: str, prompt: str, attempt: int, reframe: bool
) -> tuple[Path, str | None]:
    """Write a resume prompt for a re-attempted step, when one is due.

    Args:
        run: The run being driven.
        step_id: The step being invoked.
        prompt: The rendered prompt, nonce footer included.
        attempt: The attempt number.
        reframe: Whether this invocation is a re-attempt.

    Returns:
        The path the harness should read, and the resume prompt's path when one
        was written.

    Raises:
        Fail: The resume prompt could not be written.
    """
    task_path = run.run_dir / f"{step_id}-task-r{attempt}.md"
    if not reframe:
        return task_path, None
    resume_path = run.run_dir / f"{step_id}-resume-r{attempt}.md"
    try:
        framed = resume_frame(run, step_id) + "\n\n" + prompt
        write_bytes_atomic(resume_path, framed.encode())
    except OSError as err:
        raise Fail(f"step {step_id}: cannot write resume file ({err})") from err
    return resume_path, str(resume_path)


def write_task(run: Any, step_id: str, prompt: str) -> Path:
    """Write a step's task file for this attempt.

    Args:
        run: The run being driven.
        step_id: The step being invoked.
        prompt: The rendered prompt, nonce footer included.

    Returns:
        The task file path.

    Raises:
        Fail: The file could not be written.
    """
    path: Path = run.run_dir / f"{step_id}-task-r{run.visits[step_id]}.md"
    try:
        write_bytes_atomic(path, prompt.encode())
    except OSError as err:
        raise Fail(f"step {step_id}: cannot write task file {path} ({err})") from err
    return path


def read_signal(
    step_id: str,
    output: str,
    step: dict[str, Any],
    nonce: str | None,
    meta: dict[str, Any],
) -> tuple[str, str, bool]:
    """Find a step's completion signal, falling back to the console capture.

    Args:
        step_id: The step being invoked, for the error message.
        output: The text the harness returned.
        step: The step's definition.
        nonce: The per-invocation token.
        meta: The invoke info mapping, which may carry a mirror signal.

    Returns:
        The signal line, the step's recorded output, and whether the signal came
        from the console rather than the run log.

    Raises:
        Fail: No valid signal is visible on either channel.
    """
    when = list(step["when"]) if "when" in step else None
    signal = find_signal(output, when, nonce)
    via_mirror = False
    if signal is None and meta.get("mirror_signal"):
        # The agent signalled on its console but never wrote the run log. Route on
        # the captured line, labelled as such. The log text stays the recorded
        # output, annotated with its provenance, so the ledger's output hash still
        # describes exactly what was stored.
        signal = str(meta["mirror_signal"])
        via_mirror = True
        output += MIRROR_NOTE.format(signal=signal, capture=meta.get("tui_log"))
    if signal is None:
        raise Fail(
            f"step {step_id}: missing expected signal; last line was: "
            f"{last_line(output)}"
        )
    return signal, output, via_mirror


__all__ = [
    "NONCE_BYTES",
    "STEP_GUARD",
    "drive",
    "frame_resume",
    "read_signal",
    "write_task",
]
