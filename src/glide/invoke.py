# Copyright 2026 Agent Memoir Developers (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Invoking one step's harness, and announcing it.

The engine's view of a step is deliberately thin: print a banner naming the task
file, the run log, and any harness that was skipped; spawn the CLI attached; wait
for the signal; return the run log as the step's output.

One rule here is easy to get backwards. **A nonzero harness exit fails the step
only when the run log carries no valid signal.** A TUI that is closed on purpose
— which is what the engine itself does once the signal is stable — exits nonzero
by design, so treating any nonzero exit as a failure would fail steps that
succeeded. A missing or empty log, by contrast, always fails: there is no evidence
the step ran at all.
"""

from __future__ import annotations

import contextlib
import re
import sys
import time
from pathlib import Path
from typing import Any

from glide.errors import Fail
from glide.harness.catalog import cmd_probe_problem
from glide.harness.launch import (
    CMD_BINARY,
    PERMISSIONS_AUTO_APPROVED,
    TASK_POINTER,
    build_launch,
    resolve_harness,
)
from glide.ptyrun import run_attached
from glide.signals import log_done

# The per-invocation banner, so an operator watching a long run can see at a
# glance which step is live and where its evidence goes.
BANNER_ART = r"""
█▀▀█  █    █████  █▀▀▄  █▀▀█
█     █      █    █  █  █
█ ▀▀  █      █    █  █  █▀▀
█  █  █      █    █  █  █
█▄▄█  █▄▄▄ █████  █▄▄▀  █▄▄█
"""

_BAR = "=" * 76


def banner(
    cli: str,
    harness: str,
    task_path: Path,
    log_path: Path,
    skipped: list[tuple[str, str]] | None = None,
) -> None:
    """Announce the start of a step.

    The skipped list is printed because an operator watching a stage run a model
    that is not the head of its list needs to know which entries were missing and
    why, rather than being left to wonder whether the rotation is broken.

    Args:
        cli: The CLI word, for the banner's harness line.
        harness: The harness id this step will use.
        task_path: The task file the harness will read.
        log_path: The run log the harness must write.
        skipped: ``(harness_id, missing_binary)`` pairs walked over.

    Returns:
        Nothing.
    """
    print(f"\n{_BAR}{BANNER_ART}{_BAR}")
    print(f"  STEP     {Path(task_path).stem}      HARNESS  {harness} ({cli})")
    if skipped:
        print(
            "  SKIPPED  "
            + ", ".join(f"{h} ({binary} not on PATH)" for h, binary in skipped)
        )
    print(f"  TASK     {task_path}")
    print(f"  LOG      {log_path}")
    print("  Watch it work in this pane. Ctrl-C kills the step;")
    print("  rerunning the same command resumes it.")
    print(_BAR, flush=True)


def usage_path(run_dir: Path, step_id: str, attempt: int, cli: str) -> Path | None:
    """Return where a harness should write its usage report, when it supports one.

    Args:
        run_dir: The run directory.
        step_id: The step being invoked.
        attempt: The attempt number.
        cli: The CLI word.

    Returns:
        The usage-report path, or ``None`` for a CLI with no such feature.
    """
    if cli != "hermes":
        return None
    return run_dir / f"{step_id}-usage-r{attempt}.json"


def _cmd_session_name(
    step_id: str, attempt: int, nonce: str | None, started: float
) -> str:
    """Return a unique display name for one cmd step attempt.

    Args:
        step_id: The step being invoked.
        attempt: The attempt number.
        nonce: The per-invocation token, when one was issued.
        started: Epoch seconds from before the harness was launched.

    Returns:
        A ``-n`` value unique to this invocation.
    """
    base = re.sub(r"[^A-Za-z0-9_-]+", "-", f"glide-{step_id}-r{attempt}")
    suffix = nonce[:8] if nonce else str(int(started))
    suffix = re.sub(r"[^A-Za-z0-9_-]+", "-", suffix).strip("-") or "x"
    return f"{base}-{suffix}"[:64]


def record_usage(
    run_dir: Path,
    step_id: str,
    attempt: int,
    cli: str,
    repo: Path,
    started: float,
    session_name: str | None = None,
) -> dict[str, Any]:
    """Read what the step just cost and append it to the run's usage log.

    Telemetry must never fail a step, so every failure here is absorbed: a CLI
    with no reader, an unreadable record, or a moved storage layout all produce
    an empty record that says so. The step's own verdict is decided elsewhere.
    A result without ``usage_file`` carries no such key at all, so merging it
    never clobbers a path the caller already recorded.

    Args:
        run_dir: The run directory.
        step_id: The step being invoked.
        attempt: The attempt number.
        cli: The CLI word.
        repo: The working directory the harness ran in.
        started: Epoch seconds from before the harness was launched.
        session_name: The display name passed to ``cmd -n``, for exact lookup.

    Returns:
        A summary mapping for the step's event, with ``recorded`` telling whether
        any call was actually found.
    """
    from glide.harness.usage import usage_line
    from glide.harness.usage_read import READABLE_CLIS, read_usage

    if cli not in READABLE_CLIS:
        return {"usage": "unsupported"}
    try:
        usage = read_usage(cli, repo, started, session_name)
    except Exception:  # noqa: BLE001 - telemetry cannot fail a step
        return {"usage": "unreadable"}
    if not usage.calls:
        return {"usage": "no-record"}
    path = run_dir / f"{step_id}-usage-r{attempt}.jsonl"
    try:
        with path.open("a", encoding="utf-8") as handle:
            handle.write(usage_line(usage) + "\n")
    except OSError:
        return {"usage": "unwritable"}
    return {
        "usage": "recorded",
        "usage_file": str(path),
        "usage_calls": len(usage.calls),
        "usage_cached_read": usage.total.cached_read,
        "usage_cache_hit_rate": usage.cache_hit_rate,
    }


def invoke(
    harness: str,
    task_path: Path,
    log_path: Path,
    *,
    when: list[str] | None = None,
    nonce: str | None = None,
    sid: str | None = None,
    stage_name: str = "",
    skipped: list[tuple[str, str]] | None = None,
    run_dir: Path | None = None,
    repo: Path | None = None,
) -> tuple[str, dict[str, Any]]:
    """Run one step's harness attached, and return its run log.

    Args:
        harness: The harness id from the run's plan.
        task_path: The rendered task file the harness reads.
        log_path: The run log the harness must write.
        when: The step's routing map keys, or ``None`` for an end step.
        nonce: The per-invocation token, or ``None``.
        sid: The step id, for usage-report naming.
        stage_name: The stage's agent name, for CLIs that name one.
        skipped: ``(harness_id, missing_binary)`` pairs to show in the banner.
        run_dir: The run directory, for usage reports.
        repo: The working directory for the child.

    Returns:
        The run log text, which doubles as the step's output, and an info mapping.

    Raises:
        Fail: The CLI rejected the model or effort, the binary is missing, the
            agent never wrote a usable log, or the harness exited nonzero having
            written no valid signal.
    """
    from glide.harness.registry import ensure_harness_path

    ensure_harness_path()
    ref = resolve_harness(harness)
    model = ref.qualified
    if ref.cli == CMD_BINARY:
        # Reject a bad model or effort here, before the session starts. The CLI
        # reports both for free, so the run stops as a config error with the
        # CLI's own reason instead of hanging on a session that never writes a
        # run log. This probe fails open by design: an unrecognisable answer lets
        # the step proceed, and the CLI's own pre-inference rejection is the
        # backstop.
        problem = cmd_probe_problem(model, ref.effort)
        if problem:
            raise Fail(
                f"{CMD_BINARY} rejected model {model!r}"
                + (f" with effort {ref.effort!r}" if ref.effort else "")
                + f": {problem}"
            )
    usage = (
        usage_path(run_dir, sid or "step", _attempt_of(task_path), ref.cli)
        if run_dir is not None and sid
        else None
    )
    # Taken before the launch so the usage reader can bound its search to
    # sessions this invocation could have started. A neighbouring session in the
    # same project, even one started in the same second from another directory,
    # falls outside the directory filter.
    started = time.time()
    attempt = _attempt_of(task_path)
    session_name: str | None = None
    if ref.cli == CMD_BINARY and sid:
        session_name = _cmd_session_name(sid, attempt, nonce, started)
    launch = build_launch(
        ref,
        TASK_POINTER.format(path=task_path),
        stage_name=stage_name or "glide_stage",
        task_path=str(task_path),
        usage_path=str(usage) if usage else None,
        session_name=session_name,
    )
    banner(ref.cli, harness, task_path, log_path, skipped)
    reminder = {"enabled": ref.cli in PERMISSIONS_AUTO_APPROVED}
    from glide.reminder import default_plan

    reminder = {**default_plan(), **reminder}
    try:
        text, code, info = run_attached(
            launch.cmd,
            log_path,
            when,
            nonce,
            cwd=str(repo) if repo else None,
            env=launch.env,
            autosubmit=launch.autosubmit,
            reminder=reminder,
        )
    except Exception:
        if run_dir is not None and sid and repo is not None:
            with contextlib.suppress(Exception):
                record_usage(
                    run_dir, sid, attempt, ref.cli, repo, started, session_name
                )
        raise
    if code != 0 and not log_done(text, when, nonce) and not info.get("mirror_signal"):
        if run_dir is not None and sid and repo is not None:
            with contextlib.suppress(Exception):
                record_usage(
                    run_dir, sid, attempt, ref.cli, repo, started, session_name
                )
        raise Fail(f"{launch.cmd[0]} exited {code} (step failed; rerun to resume)")
    meta: dict[str, Any] = {"usage_file": str(usage)} if usage else {}
    meta.update({key: value for key, value in info.items() if value is not None})
    if run_dir is not None and sid and repo is not None:
        meta.update(
            {
                key: value
                for key, value in record_usage(
                    run_dir, sid, attempt, ref.cli, repo, started, session_name
                ).items()
                if value is not None
            }
        )
    return text, meta


def _attempt_of(task_path: Path) -> int:
    """Return the attempt number encoded in a task-file name.

    Args:
        task_path: The task file.

    Returns:
        The attempt number, or ``1`` when the name carries none.
    """
    _, _, tail = Path(task_path).stem.rpartition("-task-r")
    tail = tail.removesuffix("-resume")
    try:
        return int(tail)
    except ValueError:
        return 1


def announce(text: str) -> None:
    """Print an operator-facing line to stderr.

    Args:
        text: The line.
    """
    print(text, file=sys.stderr, flush=True)


__all__ = [
    "BANNER_ART",
    "announce",
    "banner",
    "invoke",
    "record_usage",
    "usage_path",
]
