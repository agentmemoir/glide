# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Running lifecycle hooks, and recording that they ran.

A hook is an external command. Two rules govern the call:

* **The exit code is the contract.** Zero proceeds; nonzero fails at the point
  it gates. A hook that fails is never retried and never ignored, because a gate
  that can be talked past is not a gate.
* **Context travels in the environment, and only the named context.** A hook is
  a program the engine runs, so the pipeline's inputs are *not* forwarded
  wholesale: an input may hold a path, an identifier, or a secret the host did
  not mean to hand to every command it invokes.

``on_interrupt`` is the constrained one. The operator has already cancelled, so
that hook is bounded by a much shorter deadline and its failure can never change
the exit code or touch the run's journal. Recovery is already owned by the crash
journal and the operator's own command; a hook that could interfere with them
would be a way to lose a run.
"""

from __future__ import annotations

import os
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from glide.errors import Fail, HookFailure, HookMissing, HookRefused
from glide.hooks import (
    GATING,
    LIFECYCLE_POINTS,
    Argv,
    HookSet,
    command_hash,
    program_name,
)
from glide.procgroup import run_bounded

# The environment prefix every hook sees.
ENV_PREFIX = "GLIDE_"

# Deadline for an ordinary hook, and the much shorter one for ``on_interrupt``.
HOOK_TIMEOUT_S = 300.0
INTERRUPT_TIMEOUT_S = 10.0

# The exit status reported when a hook had to be killed for exceeding its
# deadline. Distinct from any status a hook chose itself, so a hung hook is
# never mistaken for a refusing one.
TIMEOUT_EXIT = 124


@dataclass(frozen=True, slots=True)
class HookRecord:
    """One hook invocation, as recorded in the run's state.

    Attributes:
        point: The lifecycle point.
        command: The program that was declared, as a one-item list, or empty when
            the point has none. Its arguments are left out, because one can hold
            a token.
        command_sha256: The short hash of the whole command, from
            :func:`command_hash`.
        source: ``"pipeline"`` or ``"override"``.
        exit_code: The command's exit status, or ``None`` when it never ran.
        duration_ms: Wall-clock milliseconds the command took.
        skipped: The point was reached but had no runnable hook.
        error: Why a recorded hook did not run cleanly, or None.
    """

    point: str
    command: list[str]
    command_sha256: str
    source: str
    exit_code: int | None = None
    duration_ms: int | None = None
    skipped: bool = False
    error: str | None = None

    def as_json(self) -> dict[str, Any]:
        """Return the record in the shape written to the run's state.

        Returns:
            A JSON-serialisable mapping.
        """
        return {
            "point": self.point,
            "command": self.command,
            "command_sha256": self.command_sha256,
            "source": self.source,
            "exit_code": self.exit_code,
            "duration_ms": self.duration_ms,
            "skipped": self.skipped,
            "error": self.error,
        }


def hook_environment(
    context: dict[str, str], base: dict[str, str] | None = None
) -> dict[str, str]:
    """Build a hook's environment from the run's context.

    Args:
        context: The context values, already stringified.
        base: The environment to build on, defaulting to the current one.

    Returns:
        The child's environment.
    """
    env = dict(base if base is not None else os.environ)
    for key, value in context.items():
        env[f"{ENV_PREFIX}{key.upper()}"] = str(value)
    return env


def run_hook(
    hooks: HookSet,
    point: str,
    context: dict[str, str],
    *,
    cwd: Path,
    base_env: dict[str, str] | None = None,
) -> HookRecord:
    """Run one hook and return its record.

    Args:
        hooks: The effective hook set.
        point: The lifecycle point to run.
        context: The context values passed through the environment.
        cwd: The working directory for the hook.
        base_env: The environment to build on, defaulting to the current one.

    Returns:
        The invocation record. A point with no hook is recorded as skipped, so
        the run's record still shows the point was reached. A ``RECORDED`` point
        that could not run, was refused, or passed its deadline is recorded with
        its ``error`` and does not raise.

    Raises:
        Fail: The point is not a known lifecycle point.
        HookMissing: The command was not found, at a ``GATING`` point.
        HookRefused: The command exists but the kernel refused to execute it,
            which is what a filesystem mounted ``noexec`` gives, at a ``GATING``
            point.
        HookFailure: The command ran and exited nonzero, or passed its deadline,
            at a ``GATING`` point.
    """
    if point not in LIFECYCLE_POINTS:
        raise Fail(f"{point!r} is not a lifecycle point")
    argv = hooks.get(point)
    source = hooks.sources.get(point, "pipeline")
    if not argv:
        return _skipped(point, argv, source, cwd)
    program = program_name(argv, cwd)
    started = time.monotonic()
    try:
        returncode, stderr = _spawn(
            point, argv, program, {**context, "hook_point": point}, cwd, base_env
        )
    except (HookMissing, HookRefused, HookFailure) as err:
        if LIFECYCLE_POINTS[point] == GATING:
            raise
        # A command that never ran has no status. A deadline kill has one.
        status = None if isinstance(err, (HookMissing, HookRefused)) else err.exit_code
        return _timed(point, argv, program, source, started, status, error=str(err))
    record = _timed(point, argv, program, source, started, returncode)
    if returncode != 0 and LIFECYCLE_POINTS[point] == GATING:
        raise HookFailure(point, returncode, _first_line(stderr))
    return record


def _reason(err: OSError, argv: Argv, program: str, cwd: Path) -> str:
    """Say why a command did not start, without the command the system repeats.

    Args:
        err: What the system answered.
        argv: The command as an argument list.
        program: The program, as the error names it.
        cwd: The working directory for the hook, which the answer may name.

    Returns:
        The system's reason, and what to change when the name was cut.
    """
    why = str(err) if err.filename == cwd else f"[Errno {err.errno}] {err.strerror}"
    if program != argv[0] and len(argv[0].split()) > 1:
        why += (
            "; the name is cut at its first space, so write the hook as a list with "
            "each argument in its own item"
        )
    return why


def _spawn(
    point: str,
    argv: Argv,
    program: str,
    context: dict[str, str],
    cwd: Path,
    base_env: dict[str, str] | None,
) -> tuple[int, str]:
    """Run one hook command and return its exit status and stderr.

    Args:
        point: The lifecycle point, which sets the deadline.
        argv: The command as an argument list.
        program: The program, as an error names it.
        context: The context values, already including the hook point.
        cwd: The working directory for the hook.
        base_env: The environment to build on, defaulting to the current one.

    Returns:
        The command's exit status and its captured stderr.

    Raises:
        HookRefused: The kernel refused to start the command.
        HookMissing: The command was not found.
        HookFailure: The command passed its deadline and was stopped, with
            its process group and its descendants.
    """
    # An error names the program only. An argument can hold a token, and the text
    # goes to the run's record and to stdout.
    timeout = INTERRUPT_TIMEOUT_S if point == "on_interrupt" else HOOK_TIMEOUT_S
    try:
        result = run_bounded(
            argv, timeout, cwd=cwd, env=hook_environment(context, base_env)
        )
    except PermissionError as err:
        # The kernel refused to start an existing command. On a filesystem mounted
        # `noexec` that is the whole story, and it is not a missing command.
        raise HookRefused(point, program, _reason(err, argv, program, cwd)) from err
    except subprocess.TimeoutExpired as err:
        detail = f"{program!r} exceeded its deadline of {timeout:g} s"
        raise HookFailure(point, TIMEOUT_EXIT, detail) from err
    except OSError as err:
        raise HookMissing(point, program, _reason(err, argv, program, cwd)) from err
    return result.returncode, result.stderr.decode(errors="replace")


def _timed(
    point: str,
    argv: Argv,
    program: str,
    source: str,
    started: float,
    exit_code: int | None,
    *,
    error: str | None = None,
) -> HookRecord:
    """Build the record for a hook that was reached and tried to run.

    Args:
        point: The lifecycle point.
        argv: The command as an argument list.
        program: The program, as the record names it.
        source: Where the declaration came from.
        started: The monotonic time the attempt began.
        exit_code: The command's status, or ``None`` when it never ran.
        error: Why it did not run cleanly, when it did not.

    Returns:
        The invocation record.
    """
    return HookRecord(
        point=point,
        command=[program],
        command_sha256=command_hash(argv),
        source=source,
        exit_code=exit_code,
        duration_ms=int((time.monotonic() - started) * 1000),
        error=error,
    )


def run_interrupt_hook(
    hooks: HookSet, context: dict[str, str], *, cwd: Path
) -> HookRecord:
    """Run ``on_interrupt`` best-effort, so it can never change the exit.

    Args:
        hooks: The effective hook set.
        context: The context values passed through the environment.
        cwd: The working directory for the hook.

    Returns:
        The invocation record. A hook that could not run carries its ``error``
        and no exit status. A failure here is deliberately swallowed: the operator is already
        cancelling and must not be held up by the very hook told to report it.
    """
    try:
        return run_hook(hooks, "on_interrupt", context, cwd=cwd)
    except (Fail, OSError, subprocess.SubprocessError):
        return _skipped(
            "on_interrupt",
            hooks.get("on_interrupt"),
            hooks.sources.get("on_interrupt", "pipeline"),
            cwd,
        )


def _skipped(point: str, argv: Argv, source: str, cwd: Path) -> HookRecord:
    """Build the record for a point that was reached with no runnable hook.

    Args:
        point: The lifecycle point.
        argv: The declared command, empty when disabled.
        source: Where the declaration came from.
        cwd: The working directory for the hook.

    Returns:
        A skipped record.
    """
    return HookRecord(
        point=point,
        command=[program_name(argv, cwd)] if argv else [],
        command_sha256=command_hash(argv),
        source=source,
        skipped=True,
    )


def _first_line(text: str) -> str:
    """Return the first non-empty line of some output, trimmed.

    Args:
        text: Captured stdout or stderr.

    Returns:
        One readable line, or a placeholder when there is none.
    """
    for line in (text or "").splitlines():
        if line.strip():
            return line.strip()[:200]
    return "no output"


__all__ = [
    "ENV_PREFIX",
    "HOOK_TIMEOUT_S",
    "INTERRUPT_TIMEOUT_S",
    "HookRecord",
    "hook_environment",
    "run_hook",
    "run_interrupt_hook",
]
