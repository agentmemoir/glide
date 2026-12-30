# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The hook seam: the engine's only way to be told anything host-specific.

glide knows nothing about any host's phases, roadmaps, reservations, issue
tracker, or publication. Everything a host needs to do enters here, as an
external command at a named lifecycle point.

Three properties make this seam safe to build on.

**The set of points is closed.** Adding a point is an engine change, not a
config edit. An open-ended set would let a host invent a moment the engine never
promised to honour.

**A declared hook that is missing or fails stops the run at the point it
gates.** Fail-closed, per point: some gates must halt the run, others are
recorded and cannot change the outcome. Which is which is fixed in
:data:`LIFECYCLE_POINTS`, not chosen by the host.

**Hooks are recorded.** A record holds the program, a hash of the whole command,
and the exit status, without the arguments. A start that reaches an end state or
``blocked`` writes its records into ``run.json`` and its stdout payload. A repair
tick, a ``--mark-done`` that moves the run on, and an interrupted run list them in
the stdout payload only. A start that ends with a config error, a failed gating
hook included, or with a traceback, writes no hook record, and ``result.json``
never holds one. Where a record is written, a host-local override that changed
the command is visible in it.

This module owns the *declaration* side. :mod:`glide.hookrun` owns execution.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

from glide.errors import Fail
from glide.examine import is_file, refuse_nul_path
from glide.jsonio import require_mapping

# Whether a failing hook stops the run or is only recorded.
GATING = "gating"
RECORDED = "recorded"

# The closed set of lifecycle points, each with what a failure means. ``pre_step``
# and ``post_step`` gate their own step: a step that ran without the check the
# host asked for has not been checked, and a step recorded as complete before its
# own gate ran has been recorded on incomplete evidence.
LIFECYCLE_POINTS: dict[str, str] = {
    "pre_run": GATING,
    "pre_step": GATING,
    "post_step": GATING,
    "post_run": RECORDED,
    "on_blocked": RECORDED,
    "on_interrupt": RECORDED,
}

# The name of the host-local override file inside the XDG config directory.
OVERRIDE_FILENAME = Path("glide") / "hooks.toml"

# A hook command is a list of strings. A bare string is accepted as a one-element
# command, because that is what a TOML author naturally writes.
Argv = tuple[str, ...]

# Where a hook's command came from, recorded per run.
SOURCE_PIPELINE = "pipeline"
SOURCE_OVERRIDE = "override"


def default_override_path() -> Path:
    """Return the host-local override file's path, resolved at call time.

    The path is computed per call rather than at import so a caller that
    changes ``XDG_CONFIG_HOME`` — a test, or a host that sets it late — gets the
    path it actually configured.

    Returns:
        ``$XDG_CONFIG_HOME/glide/hooks.toml``, falling back to
        ``~/.config/glide/hooks.toml``.
    """
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / OVERRIDE_FILENAME


def as_argv(value: Any, label: str) -> Argv:
    """Normalise a declared hook into an argument list.

    Args:
        value: The declared value: a string or a list of strings.
        label: The lifecycle point, for error messages.

    Returns:
        The command as an argument list. An empty list means "no hook here",
        which is a real declaration worth recording, not an absence.

    Raises:
        Fail: The value is not a string or list of strings, a part is empty, or
            a part holds a NUL character.
    """
    if isinstance(value, str):
        parts = [value]
    elif isinstance(value, list):
        parts = [str(part) for part in cast("list[object]", value)]
    else:
        raise Fail(f"hook {label}: must be a string or a list of strings")
    if any(not part for part in parts):
        raise Fail(f"hook {label}: contains an empty argument")
    for part in parts:
        refuse_nul_path(part, f"hook {label}")
    return tuple(parts)


@dataclass(frozen=True, slots=True)
class HookSet:
    """The effective hooks for one run.

    Attributes:
        commands: Point to its argument list. A point mapped to an empty tuple
            was explicitly disabled for this run, which is recorded as a
            difference from the versioned declaration.
        sources: Point to where its command came from: ``"pipeline"`` for the
            versioned declaration, ``"override"`` for the host-local file.
    """

    commands: dict[str, Argv] = field(default_factory=lambda: {})
    sources: dict[str, str] = field(default_factory=lambda: {})

    def get(self, point: str) -> Argv:
        """Return a point's command.

        Args:
            point: The lifecycle point name.

        Returns:
            The argument list, empty when the point has no runnable hook.
        """
        return self.commands.get(point, ())

    def runs(self, point: str) -> bool:
        """Whether a point has a runnable hook.

        Args:
            point: The lifecycle point name.

        Returns:
            Whether the point is declared with a non-empty command.
        """
        return bool(self.commands.get(point))

    def declared_points(self) -> list[str]:
        """Return every point this run resolved a command for.

        Returns:
            Point names, in lifecycle order, including points explicitly
            disabled for this run.
        """
        return [point for point in LIFECYCLE_POINTS if point in self.commands]


def resolve_hooks(
    declared: dict[str, Any] | None,
    override_path: Path | None = None,
) -> HookSet:
    """Resolve the effective hook set for a run.

    Args:
        declared: The pipeline's ``hooks`` block, which is the source of truth.
        override_path: The host-local override file, read when it exists.

    Returns:
        The effective hooks, each tagged with where it came from.

    Raises:
        Fail: A declaration or override names an unknown lifecycle point, or has
            a malformed value. An unknown point is refused rather than ignored: a
            typo in a point name would otherwise disable a gate silently, which
            is the exact failure mode the closed set exists to prevent.
    """
    commands: dict[str, Argv] = {}
    sources: dict[str, str] = {}
    block = require_mapping(
        declared or {},
        "pipeline hooks",
        "pipeline hooks must be a mapping of lifecycle point to command",
    )
    for point, value in block.items():
        _check_known_point(point, f"pipeline hooks: {point!r}")
        commands[point] = as_argv(value, point)
        sources[point] = SOURCE_PIPELINE

    path = override_path if override_path is not None else default_override_path()
    if is_file(Path(path), "hook override"):
        for point, argv in _read_override(Path(path)).items():
            commands[point] = argv
            sources[point] = SOURCE_OVERRIDE
    return HookSet(commands=commands, sources=sources)


def _check_known_point(point: Any, label: str) -> None:
    """Refuse a hook point that is not in the closed set.

    Args:
        point: The declared point name.
        label: Where the declaration came from, for the error message.

    Raises:
        Fail: The point is not a known lifecycle point.
    """
    if point not in LIFECYCLE_POINTS:
        raise Fail(
            f"{label} is not a lifecycle point; known points are "
            f"{sorted(LIFECYCLE_POINTS)}"
        )


def _read_override(path: Path) -> dict[str, Argv]:
    """Read the host-local hook override file.

    Args:
        path: The override file.

    Returns:
        Point to its argument list.

    Raises:
        Fail: The file is unreadable, is not valid TOML, names an unknown point,
            or has a malformed value.
    """
    try:
        data = tomllib.loads(path.read_text())
    except (OSError, ValueError, RecursionError) as err:
        raise Fail(f"hook override {path.name} is unusable ({err})") from err
    block = require_mapping(
        data.get("hooks") or {},
        f"hook override {path.name}: [hooks]",
        f"hook override {path.name}: [hooks] must be a table",
    )
    resolved: dict[str, Argv] = {}
    for point, value in block.items():
        _check_known_point(point, f"hook override {path.name}: {point!r}")
        resolved[point] = as_argv(value, point)
    return resolved


def command_hash(argv: Argv) -> str:
    """Return a stable hash of a hook command, for the run's record.

    The hash is what makes a host-local override *visible* after the fact: the
    record shows that the command that ran differs from the one the pipeline
    declared, without the record having to store the full command.

    Args:
        argv: The command as an argument list.

    Returns:
        A short hex digest.
    """
    return hashlib.sha256("\x00".join(argv).encode()).hexdigest()[:16]


def program_name(argv: Argv, cwd: Path) -> str:
    """Return the program a command names, without its arguments.

    A hook written as one string is one item, so its arguments are in that item. A
    program that exists, as a path or on ``PATH``, is named whole, also when its own
    name holds a space or an equals sign.

    Args:
        argv: The command, not empty.
        cwd: The working directory for the hook.

    Returns:
        The first item when it names a program, else its first word, with ``...``
        for the text after an equals sign.
    """
    first = argv[0]
    words = first.split()
    # An item of spaces only has no word, and nothing to leave out.
    word = words[0] if len(words) > 1 else first
    for name in (first, word):
        # `Path.is_file` raises when the arguments make the name too long.
        if shutil.which(name) or os.path.isfile(cwd / name):  # noqa: PTH113 - is_file raises on a long name
            return name
    # `NAME=value program` is how a shell sets a variable for one command.
    name, equals, _ = word.partition("=")
    return f"{name}=..." if equals else word


__all__ = [
    "GATING",
    "LIFECYCLE_POINTS",
    "OVERRIDE_FILENAME",
    "RECORDED",
    "SOURCE_OVERRIDE",
    "SOURCE_PIPELINE",
    "Argv",
    "HookSet",
    "as_argv",
    "command_hash",
    "default_override_path",
    "program_name",
    "resolve_hooks",
]
