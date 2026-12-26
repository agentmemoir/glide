# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The stage-file format.

A stage file is one markdown document with YAML frontmatter. The frontmatter
declares everything the engine needs to know about the step — which harnesses it
may rotate through, what it renders — and the body is the prompt.

Two rules make the format safe to edit:

* **The stage owns its models.** The ``harness`` list and the ``harness_names``
  display names live in the same file, so adding or changing a model is a
  one-file change and cannot drift from the name the prompt renders.
* **Undeclared text is an error.** Every ``{{TOKEN}}`` in the body must be
  declared in ``placeholders`` (or be ``{{harness}}``), and every declared
  placeholder must be bound by the pipeline. A typo in a token name is caught
  here rather than being silently shipped to an agent as literal braces.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

import yaml

from glide.errors import Fail
from glide.harness.registry import HARNESS_RE, parse_harness
from glide.jsonio import require_mapping, require_names

# A body token: ``{{NAME}}`` where NAME is an identifier.
TOKEN_RE = re.compile(r"\{\{([A-Za-z_][A-Za-z0-9_]*)\}\}")

# The token the engine resolves per invocation. It is never declared by a stage
# and never bound by a pipeline: it names the model actually running.
HARNESS_TOKEN = "harness"

# What PyYAML raises for text it cannot decode: its own error, the plain errors of
# its scalar constructors, such as a date in month 99, and its recursion limit.
YAML_ERRORS = (
    yaml.YAMLError,
    ValueError,
    LookupError,
    ArithmeticError,
    AttributeError,
    RecursionError,
)

# Frontmatter keys a stage file may declare. An unknown key is a typo, and a
# typo here means a setting the author believed was in force was not.
STAGE_KEYS = frozenset(
    {
        "name",
        "harness",
        "harness_names",
        "placeholders",
        "description",
        "role",
        "workers",
    }
)

# Frontmatter keys without which a stage cannot run.
_REQUIRED_KEYS = ("name", "harness", "placeholders")

# A typed stand-in for an absent optional mapping, so a default read at a call
# site does not hand an untyped empty dict to the helper that reads it.
_NO_NAMES: dict[str, Any] = {}

_FRONTMATTER_FENCE = "---"


@dataclass(frozen=True, slots=True)
class Stage:
    """One parsed stage file.

    Attributes:
        name: The agent name, used where a CLI needs to name the stage.
        body: The prompt, with ``{{TOKEN}}`` placeholders still unresolved.
        placeholders: Declared placeholder names, mapped to their descriptions.
        harnesses: The declared harness ids, in rotation order.
        harness_names: Display name per harness id.
        workers: Paths this stage may spawn, relative to the stage file.
        role: An optional role label for operator-facing output.
        description: An optional one-line description.
    """

    name: str
    body: str
    placeholders: dict[str, str] = field(default_factory=lambda: {})
    harnesses: tuple[str, ...] = ()
    harness_names: dict[str, str] = field(default_factory=lambda: {})
    workers: tuple[str, ...] = ()
    role: str | None = None
    description: str | None = None

    def display_name(self, harness: str) -> str:
        """Return the human-readable name for a harness id.

        An id this stage does not declare falls back to the raw id rather than
        failing. A ledger written by an older pipeline may name a harness the
        current stage file no longer lists, and that record still has to be
        readable for forensics.

        Args:
            harness: The harness id.

        Returns:
            The display name, or the raw id.
        """
        return self.harness_names.get(harness, harness)

    def body_tokens(self) -> set[str]:
        """Return every ``{{TOKEN}}`` name the body uses.

        Returns:
            The token names, excluding the runner-provided ``harness`` token.
        """
        return set(TOKEN_RE.findall(self.body))


def load_stage(path: Path) -> Stage:
    """Load and validate one stage file.

    Args:
        path: The stage file to read.

    Returns:
        The parsed stage.

    Raises:
        Fail: The frontmatter is missing, malformed, or incomplete; a harness id
            is unknown; a harness has no display name; or ``placeholders`` is
            not a mapping.
    """
    try:
        text = Path(path).read_text()
    except (OSError, UnicodeDecodeError) as err:
        raise Fail(f"{path.name}: cannot read stage file ({err})") from err
    parts = text.split(_FRONTMATTER_FENCE, 2)
    if len(parts) < 3 or parts[0].strip():
        raise Fail(f"{path.name}: missing frontmatter delimited by ---")
    try:
        loaded = yaml.safe_load(parts[1])
    except YAML_ERRORS as err:
        raise Fail(f"{path.name}: frontmatter does not parse ({err})") from err
    meta = require_mapping(loaded, f"{path.name}: frontmatter")
    for key in meta:
        if key not in STAGE_KEYS:
            raise Fail(f"{path.name}: unknown stage key {key!r}")
    for key in _REQUIRED_KEYS:
        if key not in meta:
            raise Fail(f"{path.name}: stage missing {key!r}")

    harnesses = _load_harnesses(path, meta["harness"])
    names = _load_harness_names(path, meta.get("harness_names", _NO_NAMES), harnesses)
    placeholders = require_mapping(
        meta["placeholders"],
        f"{path.name}: placeholders",
        f"{path.name}: placeholders must be a mapping",
    )
    workers = require_names(
        meta.get("workers") or [],
        f"{path.name}: workers",
        f"{path.name}: workers must be a list of paths",
    )

    return Stage(
        name=str(meta["name"]),
        body=parts[2],
        placeholders=dict(placeholders),
        harnesses=tuple(harnesses),
        harness_names=names,
        workers=tuple(workers),
        role=meta.get("role"),
        description=meta.get("description"),
    )


def _load_harnesses(path: Path, declared: object) -> list[str]:
    """Validate the ``harness`` key and return it normalised to a list.

    Args:
        path: The stage file, for error messages.
        declared: The frontmatter value.

    Returns:
        The harness ids, in rotation order.

    Raises:
        Fail: The value is not a well-formed id, or names an unknown CLI.
    """
    raw = cast("list[object]", declared) if isinstance(declared, list) else [declared]
    if not raw or not all(isinstance(h, str) and HARNESS_RE.fullmatch(h) for h in raw):
        raise Fail(
            f"{path.name}: harness must be "
            "'<cli>:<provider>/<model>[@<effort>]' (provider and effort "
            "optional) or a list of them"
        )
    ids = [str(item) for item in raw]
    for harness in ids:
        parse_harness(harness)
    return ids


def _load_harness_names(
    path: Path, declared: object, harnesses: list[str]
) -> dict[str, str]:
    """Validate ``harness_names`` and check it covers every declared harness.

    A missing display name is refused rather than defaulted, because the name is
    what every rendered prompt and every completion record shows. Falling back to
    the raw id here would put a model slug in front of a human.

    Args:
        path: The stage file, for error messages.
        declared: The frontmatter ``harness_names`` value.
        harnesses: The stage's declared harness ids.

    Returns:
        The display-name mapping.

    Raises:
        Fail: The value is not a mapping, is empty, or omits a harness.
    """
    declared_names = require_mapping(
        declared,
        f"{path.name}: harness_names",
        f"{path.name}: harness_names must be a mapping",
    )
    if not declared_names:
        raise Fail(
            f"{path.name}: missing harness_names; every harness id needs its "
            "display name beside the harness list"
        )
    for harness in harnesses:
        if harness not in declared_names:
            raise Fail(
                f"{path.name}: harness {harness!r} has no display name in this "
                "file's harness_names; add it beside the harness list"
            )
    return {str(k): str(v) for k, v in declared_names.items()}


__all__ = ["HARNESS_TOKEN", "STAGE_KEYS", "TOKEN_RE", "Stage", "load_stage"]
