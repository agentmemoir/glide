# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Letting the operator choose this run's harness, per stage.

The engine can decide the whole map alone. This is the other producer, and it
writes the same file, so a customised run and a default run are indistinguishable
downstream.

Four rules keep the prompt from becoming a trap:

* **A step's options are its own.** Only the harness ids the stage file declares
  are offered, and only the ones whose CLI is installed. A plan picks this run's
  rotation slot; it never invents a model, because the stage file owns that list
  along with the display names and effort checks.
* **A step the ledger already completed is shown and kept.** Its harness is part
  of the completion record, so re-planning cannot rewrite history.
* **The whole map is printed and confirmed before the job starts.** Declining
  starts nothing.
* **It needs a terminal.** A piped or redirected run is refused rather than left
  waiting for a keystroke that will never come. EOF mid-prompt is also refused,
  not treated as "accept the default": a plan nobody answered must not start a
  run.
"""

from __future__ import annotations

import sys
import time
from collections.abc import Callable
from typing import Any

from glide.errors import Aborted, Fail, HarnessUnavailable
from glide.jsonio import maybe_record, nested_record
from glide.plan import StepSource

# Answers that abort the whole choice, at a per-stage prompt or the final one.
_ABORT_WORDS = ("q", "quit", "abort")


def read_choice(prompt: str) -> str:
    """Read one answer from the operator's terminal.

    The prompt goes to stderr and the answer is read from stdin, so stdout stays
    machine-readable JSON. EOF is **refused** rather than treated as the default:
    a plan nobody answered must not start a run.

    Args:
        prompt: The question to show.

    Returns:
        The stripped answer.

    Raises:
        Fail: stdin closed before the plan was confirmed.
    """
    sys.stderr.write(prompt)
    sys.stderr.flush()
    line = sys.stdin.readline()
    if line == "":
        raise Fail(
            "customize-harness: stdin closed before the harness plan was "
            "confirmed; nothing was started"
        )
    return line.strip()


def completed_harnesses(run: StepSource) -> dict[str, str]:
    """Return the harness the ledger already proves each step completed with.

    Args:
        run: The run being planned.

    Returns:
        Step id to harness id, for steps with a usable ledger entry. A malformed
        ledger yields an empty mapping: this only decides what to *offer*, and a
        broken ledger is reported properly when the step is actually read.
    """
    try:
        from glide.authority import load_ledger

        ledger = load_ledger(run.run_dir)
    except Fail:
        return {}
    if not ledger:
        return {}
    steps = nested_record(ledger, "steps", "ledger steps")
    done: dict[str, str] = {}
    for sid, raw in steps.items():
        entry = maybe_record(raw)
        harness = None if entry is None else entry.get("harness")
        if isinstance(harness, str) and harness:
            done[sid] = harness
    return done


def apply_choice(entry: dict[str, Any], index: int, selected_by: str) -> None:
    """Point one plan entry at an option and keep its counters sound.

    An operator pick advances the rotation past the chosen slot and records **no**
    availability skip: the choice was made, not forced by a missing binary.
    Recording a skip here would make the next run step over a slot the operator
    never refused.

    Args:
        entry: The plan entry to change, in place.
        index: The chosen option's index.
        selected_by: Who chose it: ``"operator"`` or ``"ledger"``.
    """
    option = entry["options"][index]
    entry["index"] = index
    entry["harness"] = option["harness"]
    entry["display"] = option["display"]
    entry["offset"] = index
    entry["next_count"] = index + 1
    entry["skipped"] = []
    entry["selected_by"] = selected_by


def resolve_answer(answer: str, entry: dict[str, Any]) -> tuple[int | None, str]:
    """Map one typed answer to an option index plus a complaint.

    The option number, the harness id, and the display name are all accepted, so
    the operator can type whichever of the three they can actually see. An empty
    answer keeps the current choice.

    Args:
        answer: What the operator typed.
        entry: The plan entry being chosen for.

    Returns:
        The chosen index, or ``None`` when the operator aborted; and a complaint
        to show, empty when the answer was accepted.
    """
    if answer.lower() in _ABORT_WORDS:
        return None, ""
    options = entry["options"]
    if not answer:
        return entry["index"], ""
    if answer.isdigit() and 1 <= int(answer) <= len(options):
        index = int(answer) - 1
    else:
        index = next(
            (
                i
                for i, o in enumerate(options)
                if answer in (o["harness"], o["display"])
            ),
            -1,
        )
        if index < 0:
            return index, f"{answer!r} is not one of the options"
    if not options[index]["available"]:
        return index, (
            f"option {index + 1} is not installed: "
            f"{options[index]['binary']} is not on PATH"
        )
    return index, ""


def choose_step(
    sid: str,
    entry: dict[str, Any],
    display_of: Callable[[str], str],
    locked: str | None,
    record_as: str | None = None,
) -> None:
    """Show one step's options and record the operator's choice.

    Args:
        sid: The step id.
        entry: The plan entry to change in place.
        display_of: Callable mapping a harness id to its display name.
        locked: The harness the ledger already proved this step completed with,
            or ``None``.
        record_as: The step's ``record_as`` label from the pipeline. The
            header shows it, because a plan entry never holds it.

    Raises:
        Aborted: The operator typed ``q``.
        HarnessUnavailable: No option for this step is installed.
        Fail: stdin closed mid-prompt.
    """
    label = record_as or entry.get("display", sid)
    print(f"\n  step {sid} ({label})", file=sys.stderr)
    if locked:
        # The ledger is the authority for a completed step: its harness is part
        # of the completion record, so re-planning cannot rewrite it.
        entry["harness"] = locked
        entry["display"] = display_of(locked)
        entry["locked"] = True
        entry["selected_by"] = "ledger"
        print(
            f"    already completed as {entry['display']} [{locked}] - kept "
            "from the ledger",
            file=sys.stderr,
        )
        return
    entry.pop("locked", None)
    options = entry["options"]
    for number, option in enumerate(options, 1):
        state = (
            "available"
            if option["available"]
            else f"MISSING binary: {option['binary']} not on PATH"
        )
        print(
            f"    {number}) {option['display']} [{option['harness']}] - {state}",
            file=sys.stderr,
        )
    installed = [i for i, o in enumerate(options) if o["available"]]
    if not installed:
        raise HarnessUnavailable(sid, [o["harness"] for o in options], _binary_of)
    if len(installed) == 1:
        apply_choice(entry, installed[0], "operator")
        print("    only installed option; using it without asking", file=sys.stderr)
        return
    while True:
        answer = read_choice(
            f"    choose 1-{len(options)} (Enter keeps "
            f"{entry['index'] + 1}, q aborts): "
        )
        index, complaint = resolve_answer(answer, entry)
        if index is None:
            raise Aborted(f"operator aborted the harness choice for step {sid}")
        if complaint:
            print(f"    {complaint}", file=sys.stderr)
            continue
        apply_choice(entry, index, "operator")
        return


def prompt_plan(
    run: StepSource,
    plan: dict[str, Any],
    display_of: Callable[[str], str],
    *,
    isatty: bool | None = None,
) -> dict[str, Any]:
    """Let the operator choose the harness for every stage, then confirm.

    Args:
        run: The run being planned.
        plan: The plan to edit in place.
        display_of: Callable mapping a harness id to its display name.
        isatty: Whether stdin is a terminal. Injectable so the prompt is
            testable; it defaults to the real check, because a piped run must
            fail rather than wait for a keystroke that will never come.

    Returns:
        The same plan, marked as customised.

    Raises:
        Aborted: The operator declined the map, or typed ``q``.
        Fail: stdin is not a terminal, or closed mid-prompt.
        HarnessUnavailable: A step has no installed option.
    """
    has_terminal = sys.stdin.isatty() if isatty is None else bool(isatty)
    if not has_terminal:
        raise Fail(
            "customize-harness needs an interactive terminal (stdin is not a "
            "tty); run it from the operator terminal"
        )
    locked = completed_harnesses(run)
    print("glide: choosing one harness per stage for this run", file=sys.stderr)
    for sid, entry in plan["steps"].items():
        record_as = run.steps.get(sid, {}).get("record_as")
        choose_step(sid, entry, display_of, locked.get(sid), record_as)
    print("\nglide: harness plan for this run", file=sys.stderr)
    for sid, entry in plan["steps"].items():
        print(f"    {sid} -> {entry['display']} [{entry['harness']}]", file=sys.stderr)
    answer = read_choice("  start the run with this plan? [y/N] ")
    if answer.lower() not in ("y", "yes"):
        raise Aborted(f"operator declined the harness plan (answered {answer!r})")
    plan["source"] = "custom"
    plan["confirmed_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    return plan


def _binary_of(harness: str) -> str:
    """Return the executable a harness id invokes.

    Args:
        harness: The harness id.

    Returns:
        The binary name.
    """
    from glide.harness.registry import binary_for

    return binary_for(harness)


__all__ = [
    "apply_choice",
    "choose_step",
    "completed_harnesses",
    "prompt_plan",
    "read_choice",
    "resolve_answer",
]
