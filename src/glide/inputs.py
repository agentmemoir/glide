# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The pipeline ``inputs`` block, and the per-binding source rules.

Both live here because they are the two places where a pipeline file can quietly
mean something other than what it says: an input whose type is declared but not
enforced, or a binding whose source names a step that does not exist. Both are
validated up front so the core can treat them as trusted.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from glide.errors import Fail
from glide.jsonio import maybe_record, require_mapping

# Accepted values for an input spec's ``type``.
INPUT_TYPES = frozenset({"str", "int", "path"})

# Keys an input spec mapping may carry, beyond the shorthand.
_SPEC_KEYS = frozenset({"type", "default", "required", "description"})


@dataclass(frozen=True, slots=True)
class InputSpec:
    """One declared pipeline input.

    Attributes:
        name: The input's name, as passed to ``--input name=value``.
        type: ``"str"``, ``"int"``, or ``"path"``. A path names a file under the
            repository root; see :func:`require_paths`.
        default: The value used when the operator supplies none.
        required: Whether the run must not start without it.
        description: Optional help text.
    """

    name: str
    type: str = "str"
    default: str | int | None = None
    required: bool = False
    description: str | None = None

    def convert(self, raw: str) -> str | int:
        """Convert one operator-supplied string to this input's type.

        Args:
            raw: The value as typed after ``=``.

        Returns:
            The converted value.

        Raises:
            Fail: The value does not parse as the declared type. An input typed
                ``int`` and handed ``seven`` must stop here, not format itself
                into a prompt as the word ``seven``.
        """
        if self.type == "int":
            try:
                return int(raw)
            except ValueError as err:
                raise Fail(
                    f"input {self.name!r} needs an integer, got {raw!r}"
                ) from err
        return raw


def validate_inputs(declared: object) -> dict[str, InputSpec]:
    """Validate the ``inputs`` block and return it as specs.

    A bare value is shorthand for a string input with that default. A mapping
    may add ``type``, ``required``, and ``description``.

    Args:
        declared: The pipeline's ``inputs`` value.

    Returns:
        Input name to its spec.

    Raises:
        Fail: The block is not a mapping, or a spec is malformed.
    """
    block = require_mapping(
        declared, "pipeline inputs", "pipeline inputs must be a mapping"
    )
    specs: dict[str, InputSpec] = {}
    for name, spec in block.items():
        fields = maybe_record(spec)
        if fields is None:
            specs[str(name)] = InputSpec(name=str(name), default=spec)
            continue
        unknown = set(fields) - _SPEC_KEYS
        if unknown:
            raise Fail(f"input {name!r}: unknown keys {sorted(map(str, unknown))}")
        kind = fields.get("type", "str")
        if not isinstance(kind, str) or kind not in INPUT_TYPES:
            raise Fail(f"input {name!r}: type must be one of {sorted(INPUT_TYPES)}")
        specs[str(name)] = InputSpec(
            name=str(name),
            type=kind,
            default=fields.get("default"),
            required=bool(fields.get("required", False)),
            description=fields.get("description"),
        )
    return specs


def resolve_inputs(
    specs: dict[str, InputSpec], overrides: dict[str, str]
) -> dict[str, str | int]:
    """Apply operator-supplied inputs over the declared defaults.

    Args:
        specs: The declared inputs.
        overrides: Raw ``name=value`` pairs from the command line.

    Returns:
        The resolved inputs, typed per each spec.

    Raises:
        Fail: An override names an undeclared input, a required input has no
            value, or a value does not parse as its declared type.
    """
    resolved: dict[str, str | int] = {}
    for name, spec in specs.items():
        if name in overrides:
            resolved[name] = spec.convert(overrides[name])
        elif spec.default is not None:
            resolved[name] = spec.convert(str(spec.default))
        elif spec.required:
            raise Fail(f"missing required input {name!r}")
    for name in overrides:
        if name not in specs:
            raise Fail(f"unknown input {name!r}")
    return resolved


def require_paths(
    specs: dict[str, InputSpec], resolved: dict[str, str | int], repo: Path
) -> None:
    """Refuse a ``path`` input that names no file.

    A relative path is taken from the repository root, the directory the run
    executes against. The check runs before any step starts, so a missing file
    stops the run before a prompt is written, and the error names the file.

    Args:
        specs: The declared inputs.
        resolved: The resolved input values.
        repo: The repository root.

    Raises:
        Fail: A path input names no file, or the path cannot be examined.
    """
    for name, spec in specs.items():
        if spec.type != "path" or name not in resolved:
            continue
        given = Path(str(resolved[name]))
        target = given if given.is_absolute() else repo / given
        try:
            found = target.is_file()
        except OSError as err:
            raise Fail(f"input {name!r}: cannot examine {target} ({err})") from err
        if not found:
            raise Fail(
                f"input {name!r} names no file: {str(resolved[name])!r} "
                f"(looked for {target})"
            )


def check_default_rounds(value: Any) -> int:
    """Validate the pipeline-wide round cap.

    Args:
        value: The ``default_rounds`` value.

    Returns:
        The validated cap.

    Raises:
        Fail: The value is not a positive integer.
    """
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        raise Fail("default_rounds must be a positive int")
    return value


__all__ = [
    "INPUT_TYPES",
    "InputSpec",
    "check_default_rounds",
    "require_paths",
    "resolve_inputs",
    "validate_inputs",
]
