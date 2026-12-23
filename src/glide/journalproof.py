# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Whether a crash journal may be replayed.

A pending commit is a claim that a step completed. It lies in the run directory, so
it is checked against the step's own evidence, as an automatic repair is, and the
``post_step`` hook runs again before anything is recorded. A claim that does not hold
is dropped with one note, and the step is decided from its own records.
"""

from __future__ import annotations

from typing import Any

from glide.cliparse import note
from glide.commit import KIND_TERMINAL, clear_pending, read_pending
from glide.errors import Fail
from glide.jsonio import read_json
from glide.repair import task_snapshot
from glide.routedecide import decide
from glide.runlog import MIRROR_NOTE, MIRROR_SUFFIX, log_text, mirror_signal
from glide.signals import find_signal, is_blocked, signal_head


def proven_pending(run: Any, current: str) -> dict[str, Any] | None:
    """Return the pending commit to replay for the step the run is at.

    Args:
        run: The run being driven.
        current: The step or end state the run is at.

    Returns:
        The pending commit, or ``None`` when there is none, when it is already
        applied, or when it does not prove a completion. The last two clear it.

    Raises:
        Fail: The journal is unreadable, malformed or names an unknown target, or the
            ``post_step`` hook refused. A refusal records nothing and keeps the
            journal, so the next resume runs the hook again without the harness.
    """
    pending = read_pending(run.run_dir)
    if pending is None:
        return None
    _check_targets(run, pending)
    step_id = str(pending["step"])
    if step_id != current and _applied(run, pending):
        clear_pending(run.run_dir)
        return None
    try:
        routed = _proven_route(run, pending, current)
    except (Fail, OSError) as err:
        clear_pending(run.run_dir)
        note(f"pending commit for step {step_id!r} dropped, not recorded: {err}")
        return None
    run.hook("post_step", step=step_id, signal=pending["signal"], routed_to=routed)
    return pending


def _check_targets(run: Any, pending: dict[str, Any]) -> None:
    """Refuse a pending commit that names a step or end state this pipeline lacks.

    Args:
        run: The run being driven.
        pending: The pending commit, shape already checked.

    Raises:
        Fail: The step, the resume target or the terminal state is unknown.
    """
    if pending["step"] not in run.steps:
        raise Fail(f"pending commit names unknown step {pending['step']!r}")
    current = pending["resume_after"].get("current")
    if current not in (*run.steps, *run.pipe.ends):
        raise Fail(f"pending commit resumes at an unknown target {current!r}")
    if pending.get("kind") == KIND_TERMINAL and (
        pending.get("terminal_state") not in run.pipe.ends
    ):
        raise Fail(
            f"pending commit ends at an unknown state {pending.get('terminal_state')!r}"
        )


def _applied(run: Any, pending: dict[str, Any]) -> bool:
    """Return whether the resume state is the one this commit writes last."""
    after = dict(pending["resume_after"])
    if "output" in pending:
        outputs = dict(after.get("outputs", {}))
        after["outputs"] = {**outputs, pending["step"]: pending["output"]}
    return bool(read_json(run.run_dir / "resume.json") == after)


def _proven_route(run: Any, pending: dict[str, Any], current: str) -> str:
    """Return where the completion routes, once the step's evidence proves it.

    Raises:
        Fail: The commit is not for this step and attempt, its signal is not one the
            attempt can give, its output is not the step's run log, or it does not
            go where the signal routes.
        OSError: The run log cannot be read.
    """
    step_id, signal = str(pending["step"]), str(pending["signal"])
    if step_id != current:
        raise Fail(f"the run is at {current!r}")
    snapshot = task_snapshot(run, step_id)
    if snapshot is None or pending["task_file"] != snapshot[0].name:
        raise Fail("it does not name the step's newest task file")
    task_path, nonce = snapshot
    step = run.steps[step_id]
    when = list(step["when"]) if "when" in step else None
    text = log_text(task_path.with_suffix(".log").read_bytes())
    capture = task_path.with_name(task_path.stem + MIRROR_SUFFIX)
    logged = find_signal(text, when, nonce)
    seen = logged or mirror_signal(text, capture, when, nonce)
    if seen != signal or is_blocked(signal_head(signal)):
        raise Fail("its signal is not in the step's run log or console capture")
    if logged is None:
        text += MIRROR_NOTE.format(signal=signal, capture=capture)
    if pending.get("output") != text:
        raise Fail("its output is not the step's run log")
    decision = decide(run, step_id, step, signal, {})
    routed = str(decision.get("state", decision.get("target")))
    if pending.get("kind") == KIND_TERMINAL:
        claimed = pending.get("terminal_state")
    else:
        claimed = pending["resume_after"].get("current")
    if claimed != routed:
        raise Fail(f"its signal routes to {routed!r}, not {claimed!r}")
    return routed


__all__ = ["proven_pending"]
