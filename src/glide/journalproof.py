# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Whether a crash journal may be replayed.

A pending commit is a claim that a step completed. It lies in the run directory, so
it is checked against the step's own evidence, as an automatic repair is, and the
``post_step`` hook runs again before anything is recorded. A claim that does not hold
is dropped with one note, and the step is decided from its own records. A completion
the ledger already holds needs no second proof: dropping its journal would lose the
output the ledger pins, and no later resume could prove the ledger.
"""

from __future__ import annotations

from typing import Any

from glide.authority import load_ledger, output_matches
from glide.cliparse import note
from glide.commit import KIND_TERMINAL, clear_pending, read_pending
from glide.dominate import require_predecessors
from glide.errors import Fail
from glide.jsonio import maybe_record, read_json
from glide.outcomerecord import BLOCKED
from glide.repair import task_snapshot
from glide.routedecide import loop_route
from glide.runlog import MIRROR_NOTE, MIRROR_SUFFIX, log_text, mirror_signal
from glide.signals import find_signal, is_blocked, signal_head


def proven_pending(
    run: Any, current: str, *, rerun: bool = False
) -> dict[str, Any] | None:
    """Return the pending commit to replay for the step the run is at.

    Args:
        run: The run being driven.
        current: The step or end state the run is at.
        rerun: Whether ``--from-step`` named that step, so the run goes on there and
            not where another step's commit routes.

    Returns:
        The pending commit, or ``None`` when there is none, when it is already
        applied, or when neither the step's evidence nor the ledger proves it. The
        last two clear it.

    Raises:
        Fail: The journal is unreadable, malformed or names an unknown target, a step
            before its step or its target has no completion record, or the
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
        if not _in_ledger(run, pending):
            clear_pending(run.run_dir)
            note(f"pending commit for step {step_id!r} dropped, not recorded: {err}")
            return None
        run.prove_authority(step_id)  # A changed task file refuses; the journal stays.
        routed = str(pending["routed_to"])
    if step_id == current or not rerun:
        require_predecessors(run, step_id, "pending commit of")
        target = _claimed_route(pending)
        if target in run.steps:
            require_predecessors(run, target, "pending commit routes to", step_id)
    run.hook("post_step", step=step_id, signal=pending["signal"], routed_to=routed)
    return pending


def holds_journal(run: Any, current: str) -> bool:
    """Return whether the ledger already holds the journal of the step the run is at.

    The ledger is then newer than the task hash in the resume state, which is from
    before the visit, so only its entry says which task file the step completed on.

    Args:
        run: The run being driven.
        current: The step the run is at.

    Raises:
        Fail: The journal is unreadable or malformed, or the ledger entry no longer
            proves, for example because its task file changed. The journal stays.
    """
    pending = read_pending(run.run_dir)
    if pending is None or pending["step"] != current or not _in_ledger(run, pending):
        return False
    run.prove_authority(current)
    return True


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
        pending.get("terminal_state") not in (BLOCKED, *run.pipe.ends)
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


def _in_ledger(run: Any, pending: dict[str, Any]) -> bool:
    """Return whether the ledger holds this commit and the resume state does not.

    That is what a crash between those two writes leaves. The entry's output hash is
    checked against the journal's output, and every other field the replay writes
    again must match the entry too. The task file is for the caller to prove: an
    entry whose task file changed still holds the commit.
    """
    step_id = pending["step"]
    try:
        ledger = load_ledger(run.run_dir)
        saved = maybe_record(read_json(run.run_dir / "resume.json"))
    except (Fail, OSError):
        return False
    entry = maybe_record(ledger["steps"].get(step_id)) if ledger else None
    if entry is None or (saved is not None and saved.get("current") != step_id):
        return False
    fields = ("signal", "harness", "task_file", "via", "routed_to", "repaired_at")
    return (
        output_matches(entry, pending.get("output", ""))
        and all(entry.get(key) == pending.get(key) for key in fields)
        and entry.get("visits")
        == pending["resume_after"].get("visits", {}).get(step_id)
        and entry.get("routed_to") == _claimed_route(pending)
    )


def _claimed_route(pending: dict[str, Any]) -> Any:
    """Return the step or end state this commit sends the run to.

    A blocked end resumes at the step that blocked, so a journal that names another
    step for it is not a claim glide makes.

    Raises:
        Fail: The journal is a blocked end that resumes at another step.
    """
    if pending.get("kind") == KIND_TERMINAL:
        end = pending.get("terminal_state")
        resume = pending["resume_after"].get("current")
        if end == BLOCKED and resume != pending["step"]:
            raise Fail(
                f"a blocked end resumes at {resume!r}, not at its own step "
                f"{pending['step']!r}"
            )
        return end
    return pending["resume_after"].get("current")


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
        raise Fail("it does not name the step's newest task file with a signal nonce")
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
    routed = loop_route(run, step_id, step, signal)
    claimed = _claimed_route(pending)
    if claimed != routed:
        raise Fail(f"its signal routes to {routed!r}, not {claimed!r}")
    return routed


__all__ = ["holds_journal", "proven_pending"]
