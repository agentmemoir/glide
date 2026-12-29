# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Per-step validation: routing targets, bindings, and their sources.

A step says what to render and where to go next. Every edge and every binding is
checked here, once, so the router can treat a validated pipeline as trusted.

The checks are strict because each one catches a mistake that would otherwise
be invisible until it cost a whole step: an edge into nothing leaves the run with
nowhere to go, a binding source naming a step that does not exist renders an
empty string, and a placeholder the stage declared but nobody bound ships
literal ``{{BRACES}}`` to a coding agent.
"""

from __future__ import annotations

import re
from typing import Any

from glide.errors import Fail
from glide.examine import refuse_nul_path
from glide.jsonio import maybe_record
from glide.stage import HARNESS_TOKEN, Stage

# The source kinds a binding value may name. Exactly one per binding.
SOURCE_KEYS = frozenset({"output", "task", "join", "prev_output"})

# ``sep`` is the one extra key allowed alongside a source kind, and only with
# ``join`` — a separator on a single source is a mistake, not a no-op.
_EXTRA_KEYS = frozenset({"sep"})

# Steps and terminal states, for resolving an edge target.
Targets = tuple[dict[str, Any], list[str]]


_STEP_ID_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*")


def check_step_id(sid: object) -> None:
    """Refuse a step id that cannot safely name a file in the run directory.

    Step ids become part of task, log, and resume file names.

    Args:
        sid: The step id, as the YAML key.

    Raises:
        Fail: The id is not a plain name.
    """
    if not isinstance(sid, str) or not _STEP_ID_RE.fullmatch(sid):
        raise Fail(
            f"step id {sid!r} must be a plain name: letters, digits, '_', '-' or '.', "
            "starting with a letter, digit or '_'"
        )


def check_target(sid: str, target: Any, steps: dict[str, Any], ends: list[str]) -> None:
    """Check that a routing target names a step or a terminal state.

    Args:
        sid: The step holding the edge, for the error message.
        target: The target name.
        steps: Every step id.
        ends: Every terminal state name.

    Raises:
        Fail: The target is not a name, or resolves nowhere.
    """
    if not isinstance(target, str) or (target not in steps and target not in ends):
        raise Fail(f"step {sid}: edge target {target!r} resolves nowhere")


def check_paths(sid: str, step: dict[str, Any]) -> None:
    """Check a step's label and the run-relative paths it names.

    Args:
        sid: The step id, for the error message.
        step: The step definition.

    Raises:
        Fail: ``record_as`` or a declared ``require_file`` is not a non-empty
            string, a path holds a NUL character, or ``snapshot`` is not a
            from/to pair of strings.
    """
    for key in ("record_as", "require_file"):
        if key in step and (not isinstance(step[key], str) or not step[key]):
            raise Fail(f"step {sid}: {key} must be a non-empty string")
    if "stage" in step:
        refuse_nul_path(str(step["stage"]), f"step {sid}: stage")
    if "require_file" in step:
        refuse_nul_path(step["require_file"], f"step {sid}: require_file")
    if "snapshot" in step:
        snapshot = maybe_record(step["snapshot"] or {})
        if snapshot is None or set(snapshot) != {"from", "to"}:
            raise Fail(f"step {sid}: snapshot needs exactly from/to")
        if not all(isinstance(snapshot[key], str) for key in ("from", "to")):
            raise Fail(f"step {sid}: snapshot needs exactly from/to")
        for key in ("from", "to"):
            refuse_nul_path(snapshot[key], f"step {sid}: snapshot {key}")


def check_bindings(sid: str, step: dict[str, Any], stage: Stage) -> None:
    """Check that a step's bindings and a stage's placeholders agree exactly.

    Args:
        sid: The step id, for error messages.
        step: The step definition.
        stage: The parsed stage file.

    Raises:
        Fail: ``harness`` is declared or bound, a placeholder is unbound, a
            binding names no declared placeholder, or the body uses a token
            nobody declared.
    """
    declared = set(stage.placeholders)
    bound = set(step["bindings"])
    # {{harness}} is engine-provided, resolved per invocation from the stage's
    # own harness list: never declared, never bound. Letting a stage declare it
    # would let a prompt pin a model the engine is about to rotate away from.
    if HARNESS_TOKEN in bound or HARNESS_TOKEN in declared:
        raise Fail(
            f"step {sid}: harness is engine-provided, not a placeholder or "
            "pipeline binding"
        )
    if declared - bound:
        raise Fail(f"step {sid}: unbound placeholders {sorted(declared - bound)}")
    if bound - declared:
        raise Fail(f"step {sid}: bindings for undeclared {sorted(bound - declared)}")
    undeclared = stage.body_tokens() - declared - {HARNESS_TOKEN}
    if undeclared:
        raise Fail(f"step {sid}: body tokens not in placeholders {sorted(undeclared)}")


def check_source(sid: str, name: str, src: Any, steps: dict[str, Any]) -> None:
    """Validate one binding's source.

    A source is a format string, a single source mapping, or a ``join`` of
    sources. Exactly one source kind per mapping, and every referenced step must
    exist.

    Args:
        sid: The step id, for error messages.
        name: The placeholder name, for error messages.
        src: The binding value.
        steps: Every step id.

    Raises:
        Fail: The source is malformed or names a step that does not exist.
    """
    if isinstance(src, str):
        return
    declared = maybe_record(src)
    kinds = [key for key in SOURCE_KEYS if key in declared] if declared else []
    if (
        declared is None
        or len(kinds) != 1
        or set(src) - SOURCE_KEYS - _EXTRA_KEYS
        or ("sep" in src and "join" not in src)
    ):
        raise Fail(f"step {sid}: binding {name!r} has unknown source {src!r}")
    for key in ("output", "task"):
        if key in src and (not isinstance(src[key], str) or src[key] not in steps):
            raise Fail(f"step {sid}: binding {name!r} {key} step resolves nowhere")
    if "join" in src:
        if not isinstance(src["join"], list) or not src["join"]:
            raise Fail(f"step {sid}: binding {name!r} join needs a non-empty list")
        if "sep" in src and not isinstance(src["sep"], str):
            raise Fail(f"step {sid}: binding {name!r} sep must be a string")
        for sub in src["join"]:
            check_source(sid, name, sub, steps)


__all__ = [
    "SOURCE_KEYS",
    "check_bindings",
    "check_paths",
    "check_source",
    "check_target",
]
