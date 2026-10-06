# Copyright 2026 Agent Memoir Developers (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""How each coding-agent CLI is launched.

Every adapter builds an **interactive** command. That is not a style choice: the
engine ends a step by watching for the agent's final-line signal, and a CLI's
headless mode (``run``, ``-p``) exits as soon as the turn goes idle, which
silently drops the signal whenever an agent pauses — for example while a
background task finishes. The session must stay open until the stage signals, so
the engine can then close it on purpose.

The harness never receives prompt text. It receives a short pointer to its task
file, which it reads first. That keeps the invocation argument list small, keeps
the prompt in one reviewable file, and means a resumed or re-rendered task does
not change how the CLI was called.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field

from glide.errors import Fail
from glide.harness.aliases import resolve_model, resolve_provider
from glide.harness.registry import HarnessRef, parse_harness

# Command Code's binary and the default agent name used when a stage does not
# supply one.
CMD_BINARY = "cmd"
OPENCODE_AGENT = "glide_stage"

# What the harness is told instead of the prompt. It restates the run-log
# contract because the agent may have summarised in chat and believe it is
# finished; a chat summary alone never counts.
TASK_POINTER = (
    "Your full task instructions are in this file: {path}\n"
    "Read that file FIRST and follow it exactly. When finished, write the "
    "required final-line signal (defined in the file) as the last line of your "
    "run log: on its own line, without a timestamp prefix, with nothing after "
    "it. Your task file ends with a per-run signal nonce: append it after your "
    "signal word. If you already summarized in chat, still append that signal "
    "line to the log file: chat text alone never counts."
)

# CLIs whose stages run with permissions already auto-approved, so no approval
# dialog can ever be waiting on the operator. The idle reminder is typed into a
# harness's own input, which is only safe on these: `cursor` and `hermes` can
# prompt the operator, and typing into a confirmation dialog would answer it.
PERMISSIONS_AUTO_APPROVED = frozenset({"opencode", "agy", "cmd"})


@dataclass(frozen=True, slots=True)
class Launch:
    """A ready-to-spawn command for one harness invocation.

    Attributes:
        cmd: The argument list. The task pointer is always last, because two of
            the adapters treat a trailing value as a prompt.
        env: Extra environment for this child, or ``None`` to inherit.
        autosubmit: Press Enter repeatedly until the stage starts. Needed by the
            opencode TUI, which pre-fills its input box but does not send it.
    """

    cmd: list[str]
    env: dict[str, str] | None = None
    autosubmit: bool = False
    usage_path: str | None = field(default=None, compare=False)


def opencode_launch(
    model: str, effort: str | None, pointer: str, stage_name: str = OPENCODE_AGENT
) -> Launch:
    """Build the opencode full-TUI launch command and its environment.

    The root TUI has no ``--model`` or ``--agent`` flags, so the model and the
    stage's reasoning effort are injected as config through
    ``OPENCODE_CONFIG_CONTENT``: the root ``model`` carries provider/model, and an
    effort adds a default primary agent whose model selector is
    ``provider/model#variant``.

    ``--standalone`` gives the TUI its own server so it reads that injected
    config. Without it the TUI attaches to a shared background service and
    ignores the injection, which silently runs the stage on the wrong model.

    Args:
        model: The qualified model, or the literal ``"auto"``.
        effort: The reasoning-effort level, or ``None``.
        pointer: The task-file pointer.
        stage_name: The agent name an effort installs.

    Returns:
        The launch to spawn.
    """
    cmd = ["opencode", "--standalone", "--auto", "--prompt", pointer]
    config: dict[str, object] = {}
    if model != "auto":
        config["model"] = model
        if effort:
            config["default_agent"] = stage_name
            config["agents"] = {
                stage_name: {"mode": "primary", "model": f"{model}#{effort}"}
            }
    if not config:
        return Launch(cmd=cmd, autosubmit=True)
    return Launch(
        cmd=cmd,
        env=dict(os.environ, OPENCODE_CONFIG_CONTENT=json.dumps(config)),
        autosubmit=True,
    )


def agy_launch(model: str, effort: str | None, pointer: str) -> Launch:
    """Build the agy launch command.

    ``-i`` takes the prompt as its *value*, so it must come last. Placed earlier
    it swallows the following token as prompt text — which silently sends
    ``--model`` to the agent instead of the CLI.

    Args:
        model: The qualified model, or the literal ``"auto"``.
        effort: The reasoning-effort level, or ``None``.
        pointer: The task-file pointer.

    Returns:
        The launch to spawn.
    """
    cmd = ["agy", "--dangerously-skip-permissions", "--model", model]
    if effort:
        cmd += ["--effort", effort]
    return Launch(cmd=cmd + ["-i", pointer])


def cursor_launch(model: str, pointer: str) -> Launch:
    """Build the cursor (``agent``) launch command.

    Args:
        model: The qualified model, or the literal ``"auto"``.
        pointer: The task-file pointer.

    Returns:
        The launch to spawn.
    """
    cmd = ["agent"]
    if model != "auto":
        cmd += ["--model", model]
    return Launch(cmd=cmd + [pointer])


def hermes_launch(ref: HarnessRef, task_path: str, usage_path: str | None) -> Launch:
    """Build the hermes launch command.

    ``--usage-file`` is a *top-level* flag: it goes before the ``chat``
    subcommand, or hermes rejects the whole invocation.

    Args:
        ref: The parsed harness reference.
        task_path: The task file to pass as ``--query-file``.
        usage_path: Where hermes should write its usage report, or ``None``.

    Returns:
        The launch to spawn.
    """
    cmd = ["hermes"]
    if usage_path:
        cmd += ["--usage-file", str(usage_path)]
    cmd += ["chat", "--query-file", str(task_path)]
    if ref.provider:
        cmd += ["--provider", ref.provider, "-m", ref.model]
    elif ref.model != "auto":
        cmd += ["-m", ref.model]
    if ref.effort:
        cmd += ["--reasoning", ref.effort]
    return Launch(cmd=cmd, usage_path=str(usage_path) if usage_path else None)


def cmd_launch(
    model: str, effort: str | None, pointer: str, session_name: str | None = None
) -> Launch:
    """Build the interactive Command Code launch command.

    ``--trust`` skips the project trust prompt and ``--skip-onboarding`` is for
    automated runs. ``--yolo`` auto-approves permissions, which the stages
    mandate and which is also what makes the idle reminder safe here: with no
    approval dialog possible, the reminder cannot answer one.

    ``-n`` labels the session with a display name so the usage reader can find
    this step's transcript afterwards by name rather than by time alone. The
    pointer is the positional initial message, so it must come last.

    Args:
        model: The qualified model, or the literal ``"auto"``.
        effort: The reasoning-effort level, or ``None``.
        pointer: The task-file pointer.
        session_name: The display name for this step's transcript, or ``None``
            to leave the session unnamed.

    Returns:
        The launch to spawn.
    """
    cmd = [CMD_BINARY, "--trust", "--yolo", "--skip-onboarding", "-m", model]
    if effort:
        cmd += ["--effort", effort]
    if session_name:
        cmd += ["-n", session_name]
    return Launch(cmd=cmd + [pointer])


def build_launch(
    ref: HarnessRef,
    pointer: str,
    *,
    stage_name: str = OPENCODE_AGENT,
    task_path: str = "",
    usage_path: str | None = None,
    session_name: str | None = None,
) -> Launch:
    """Dispatch to the adapter for ``ref.cli``.

    Args:
        ref: The parsed harness reference, with aliases already resolved.
        pointer: The task-file pointer.
        stage_name: The agent name for CLIs that name one.
        task_path: The task file, for CLIs that read it by path.
        usage_path: Usage-report destination, for CLIs that support one.
        session_name: Display name for CLIs that label a new session.

    Returns:
        The launch to spawn.

    Raises:
        Fail: The CLI has no adapter. Validation rejects this earlier; the check
            here keeps a direct caller from reaching a bare ``KeyError``.
    """
    model = ref.qualified
    if ref.cli == "opencode":
        return opencode_launch(model, ref.effort, pointer, stage_name)
    if ref.cli == "agy":
        return agy_launch(model, ref.effort, pointer)
    if ref.cli == "cursor":
        return cursor_launch(model, pointer)
    if ref.cli == "hermes":
        return hermes_launch(ref, task_path, usage_path)
    if ref.cli == "cmd":
        return cmd_launch(model, ref.effort, pointer, session_name)
    raise Fail(f"no command mapping for cli {ref.cli!r}")


def resolve_harness(harness: str) -> HarnessRef:
    """Parse a harness id and expand its aliases, per CLI.

    Args:
        harness: The harness id as written in the stage file.

    Returns:
        A reference whose provider and model are the strings the CLI expects.

    Raises:
        Fail: The id is malformed or names an unknown effort.
    """
    parsed = parse_harness(harness)
    provider = resolve_provider(parsed.cli, parsed.provider)
    model = resolve_model(parsed.cli, provider, parsed.model)
    return HarnessRef(
        cli=parsed.cli, provider=provider, model=model, effort=parsed.effort
    )


__all__ = [
    "CMD_BINARY",
    "OPENCODE_AGENT",
    "PERMISSIONS_AUTO_APPROVED",
    "TASK_POINTER",
    "Launch",
    "agy_launch",
    "build_launch",
    "cmd_launch",
    "cursor_launch",
    "hermes_launch",
    "opencode_launch",
    "resolve_harness",
]
