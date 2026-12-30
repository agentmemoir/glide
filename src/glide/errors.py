# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The engine's failure types.

Every one of these is a *fail-closed* halt. The distinction between them is
what the operator sees and what the host's hook layer can branch on; none of
them lets a run proceed silently past a condition it could not prove safe.
"""

from __future__ import annotations

from collections.abc import Callable


class Fail(Exception):
    """A config or step error: the run stops here, machine-readably.

    ``Fail`` is deliberately the only error the engine raises for a bad
    pipeline, a bad stage file, a corrupt state file, or a missing signal. A
    caller that cannot continue turns it into exit code 2.
    """


class HarnessUnavailable(Fail):
    """No harness for a step has its CLI binary on PATH.

    The halt happens before any harness is invoked and before any state file is
    written, so installing the missing CLI and resuming retries the same step.
    """

    def __init__(
        self, step: str, harnesses: list[str], binary_for: Callable[[str], str]
    ) -> None:
        """Record the step and every identifier that was tried.

        Args:
            step: The step id that had no available harness.
            harnesses: Every harness identifier the step declares, in order.
            binary_for: Callable mapping a harness id to its CLI binary, used
                only to name the executable an operator must install.
        """
        self.step = step
        self.harnesses = list(harnesses)
        lookup = binary_for
        listing = ", ".join(f"{h} ({lookup(h)})" for h in self.harnesses)
        super().__init__(
            f"step {step}: no harness is available (all listed CLIs are missing "
            f"from PATH): {listing}"
        )


class LoopCapUnrouted(Fail):
    """A step reached its round cap and declares no ``on_exhausted``.

    A pipeline error. An automatic repair lets it stop the resume as it stops the
    routing loop, and queues no retry for it.
    """


class UnusableFile(Fail):
    """A run file the engine cannot use as it is, so no retry changes the result.

    A task file that is not UTF-8 text, a symbolic link where the engine writes in
    place, or a path that leaves the run directory.
    """


class Aborted(Fail):
    """The operator declined a prompt; nothing was started.

    Distinct from :class:`Fail` because nothing ran and nothing was claimed, so
    the exit payload reports ``state: aborted`` instead of a config error.
    """


class HookFailure(Fail):
    """A declared lifecycle hook exited nonzero.

    Fail-closed by contract: a declared hook that is missing or fails stops the
    run at the point it gates. ``point`` is the lifecycle point name and
    ``exit_code`` is the hook's own exit status.
    """

    def __init__(self, point: str, exit_code: int, detail: str) -> None:
        """Record which gate failed and what the hook reported.

        Args:
            point: The lifecycle point, for example ``pre_step``.
            exit_code: The hook command's exit status.
            detail: The captured stderr, trimmed to one readable line.
        """
        self.point = point
        self.exit_code = exit_code
        self.detail = detail
        super().__init__(f"hook {point} failed (exit {exit_code}): {detail}")


class HookMissing(HookFailure):
    """A declared lifecycle hook names a command that was not found.

    Kept separate from :class:`HookFailure` because a missing command is an
    operator setup error, not a hook that ran and refused. A command that exists
    but the kernel refused to execute is :class:`HookRefused`, not this.
    """

    def __init__(self, point: str, command: str, detail: str) -> None:
        """Record the unrunnable command.

        Args:
            point: The lifecycle point that declared it.
            command: The program the hook starts, without its arguments.
            detail: The operating system's reason.
        """
        super().__init__(point, 127, f"{command!r} could not be run: {detail}")
        self.command = command


class HookRefused(HookFailure):
    """A declared lifecycle hook the kernel refused to execute.

    The command exists and its file mode is correct, but the filesystem holding
    it is mounted ``noexec``, so the kernel rejects the exec. Reporting that as a
    missing command sends the operator to install a program that is already
    there. Exit ``126`` is the conventional status for "found, but could not be
    executed".
    """

    def __init__(self, point: str, command: str, detail: str) -> None:
        """Record the refused command.

        Args:
            point: The lifecycle point that declared it.
            command: The program the hook starts, without its arguments.
            detail: The operating system's reason.
        """
        super().__init__(point, 126, f"{command!r} was refused execution: {detail}")
        self.command = command
