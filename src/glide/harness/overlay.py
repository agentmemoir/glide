# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Resolve and validate a machine's optional pipeline harness overrides."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from glide.errors import Fail
from glide.harness.registry import HARNESS_RE, parse_harness
from glide.jsonc import read_jsonc
from glide.jsonio import require_mapping, require_names

if TYPE_CHECKING:
    from glide.pipeline import Pipeline


@dataclass(frozen=True, slots=True)
class Overlay:
    """Validated replacement lists and fallback display names."""

    stages: dict[str, list[str]] = field(default_factory=lambda: {})
    names: dict[str, str] = field(default_factory=lambda: {})


def overlay_candidates(pipe_path: Path) -> list[Path]:
    """Return sibling candidates in priority order, independent of layout."""
    return [
        pipe_path.with_name(f".{pipe_path.stem}{ext}") for ext in (".json", ".jsonc")
    ]


def resolve_overlay(
    pipe_path: Path | None, explicit: Path | None = None
) -> Path | None:
    """Prefer an explicit path; otherwise select the first present sibling."""
    if explicit is not None:
        return Path(explicit)
    if pipe_path is None:
        return None
    for candidate in overlay_candidates(pipe_path):
        try:
            candidate.lstat()
        except FileNotFoundError:
            continue
        except OSError as err:
            raise Fail(f"{candidate} unreadable ({err})") from None
        return candidate
    return None


def load_overlay(path: Path, step_ids: Iterable[str]) -> Overlay:
    """Read an overlay and reject unknown fields, stages, and invalid harness ids."""
    label = str(path)
    record = require_mapping(read_jsonc(path, absent_ok=False), label)
    unknown = record.keys() - {"stages", "names"}
    if unknown:
        raise Fail(f"{label}: unknown overlay key(s): {', '.join(sorted(unknown))}")
    stages = require_mapping(record.get("stages", {}), f"{label}: stages")
    names = require_mapping(record.get("names", {}), f"{label}: names")
    known = set(step_ids)
    replacements: dict[str, list[str]] = {}
    for step_id, value in stages.items():
        if step_id not in known:
            raise Fail(f"{label}: unknown stage {step_id!r}")
        harnesses = require_names(value, f"{label}: stages.{step_id}")
        if not harnesses:
            raise Fail(f"{label}: stages.{step_id} must not be empty")
        for harness in harnesses:
            if not HARNESS_RE.fullmatch(harness):
                raise Fail(f"{label}: stages.{step_id}: bad harness ref {harness!r}")
            try:
                parse_harness(harness)
            except Fail as err:
                raise Fail(f"{label}: stages.{step_id}: {err}") from None
        replacements[step_id] = harnesses
    display: dict[str, str] = {}
    for harness, name in names.items():
        if not isinstance(name, str):
            raise Fail(f"{label}: names.{harness} must be a string")
        display[harness] = name
    return Overlay(stages=replacements, names=display)


def overlay_for(pipe: Pipeline, explicit: Path | None = None) -> Overlay | None:
    """Load a selected overlay, leaving a pipeline without one unchanged."""
    path = resolve_overlay(pipe.path, explicit)
    return None if path is None else load_overlay(path, pipe.steps)
