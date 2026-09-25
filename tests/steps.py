# Copyright 2026 Agent Memoir Developers (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Step-definition builders for tests.

Split from ``builders.py`` so the *text* builders and the *step* builders can
be read independently. Neither knows anything about the engine; they only know
the pipeline format, and a test that disagrees with the format should fail in
one place.
"""

from __future__ import annotations

from typing import Any


def one_step(**overrides: Any) -> dict[str, Any]:
    """Return a minimal valid step, with overrides applied.

    No ``stage`` key: the ``build`` fixture generates a stage file declaring
    exactly the placeholders the step binds, which keeps a hand-written step from
    drifting out of sync with the stage format. Pass ``stage=...`` to point at a
    specific file instead.

    Args:
        **overrides: Keys to replace or add.

    Returns:
        The step definition.
    """
    step: dict[str, Any] = {
        "record_as": "S",
        "bindings": {"X": "work"},
        "end": "completed",
    }
    step.update(overrides)
    return step


def edge_step(**when: str) -> dict[str, Any]:
    """Return a step that routes by signal rather than terminating.

    Args:
        **when: Signal to target.

    Returns:
        The step definition.
    """
    return {"record_as": "S", "bindings": {"X": "work"}, "when": dict(when)}


def without(step: dict[str, Any], key: str) -> dict[str, Any]:
    """Return a copy of a step with one key removed.

    Args:
        step: The step definition.
        key: The key to drop.

    Returns:
        The modified copy. Assigning ``None`` is not the same thing: the key would
        still be *present*, which the engine reads as a declaration.
    """
    copy = dict(step)
    copy.pop(key, None)
    return copy


def minimal_pipeline(**overrides: Any) -> dict[str, Any]:
    """Return a minimal valid pipeline mapping, for direct ``validate`` calls.

    Used where a test needs a deliberately malformed mapping, so the only thing
    under test is the engine's rule and not a round trip through the YAML builder.

    Args:
        **overrides: Top-level keys to replace.

    Returns:
        The mapping.
    """
    mapping: dict[str, Any] = {
        "version": 1,
        "run_dir": "run",
        "inputs": {},
        "start": "s",
        "ends": ["completed"],
        "steps": {
            "s": {
                "stage": "stages/s.md",
                "record_as": "S",
                "bindings": {"X": "work"},
                "end": "completed",
            }
        },
    }
    mapping.update(overrides)
    return mapping


__all__ = [
    "edge_step",
    "minimal_pipeline",
    "one_step",
    "without",
]
