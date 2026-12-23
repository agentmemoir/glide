# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The ``glide`` command line.

One codebase, two ways in: this module backs both the installed ``glide`` console
script and ``python -m glide``. There is no second code path.

Exit codes are the contract:

* ``0`` — the run completed.
* ``1`` — a terminal non-complete outcome: rejected, blocked, or exhausted.
* ``2`` — a config error, a declined harness plan, or a ``doctor`` report with
  a step that has no installed harness CLI. A declined plan reports
  ``state: aborted`` instead, because nothing ran and nothing was claimed.
* ``130`` — the operator pressed Ctrl-C. The resume state is kept, so the same
  command continues.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from glide.cliparse import (
    EXIT_CONFIG,
    EXIT_OK,
    PayloadParser,
    config_error_payload,
    emit,
    missing_pipeline,
    parse_inputs,
    version,
)
from glide.errors import Fail
from glide.harness.overlay import overlay_for, resolve_overlay
from glide.hooks import resolve_hooks
from glide.inputs import require_paths, resolve_inputs
from glide.pipeline import load as load_pipeline
from glide.rotation import reset_rotation, rotation_key_for, state_dir
from glide.run import Run
from glide.rundir import resolve_run_dir
from glide.runner_app import execute

# Flags that never start a job, so a harness plan has nothing to decide. Combining
# one with --customize-harness is a usage error, not a silent no-op: the operator
# must not believe they chose a model.
_NO_JOB_FLAGS = (
    "fuzz",
    "autoexit",
    "nudgecheck",
    "self_test",
    "audit_ledger",
    "migrate_ledger",
    "mark_done",
    "reset_rotation",
    "repin_head",
    "check_workers",
    "doctor",
)


def build_parser() -> argparse.ArgumentParser:
    """Build the argument parser.

    Returns:
        The parser.
    """
    parser = PayloadParser(
        prog="glide",
        description="Run a stage pipeline for coding-agent CLIs.",
    )
    parser.add_argument(
        "--version", action="store_true", help="print the installed version and exit"
    )
    # Not required at the parser level: `glide --version` must work without a
    # subcommand. main() reports a missing command itself.
    # The subparsers use the same class, so a bad flag on `glide run` answers with
    # a payload instead of argparse's usage text alone.
    sub = parser.add_subparsers(dest="command", parser_class=PayloadParser)

    run = sub.add_parser("run", help="run a pipeline")
    _add_pipeline_flags(run)

    selftest = sub.add_parser(
        "selftest", help="static harness checks, with no inference spend"
    )
    _add_pipeline_flags(selftest)
    selftest.add_argument(
        "--live", action="store_true", help="also send one-word live probes (spends)"
    )

    fuzz = sub.add_parser("fuzz", help="randomized router property trials")
    fuzz.add_argument("--trials", type=int, default=50, help="how many trials to run")

    sub.add_parser(
        "autoexit", help="scripted auto-exit checks with a fake harness (no spend)"
    )

    sub.add_parser(
        "nudgecheck",
        help="scripted idle-reminder checks over a pty, with a fake TUI (no spend)",
    )

    workers = sub.add_parser(
        "check-workers", help="static worker-contract check, derived from a pipeline"
    )
    workers.add_argument("--pipeline", help="path to the pipeline YAML file")

    doctor = sub.add_parser("doctor", help="report which harness CLIs are installed")
    _add_pipeline_flags(doctor)

    return parser


def _add_pipeline_flags(parser: argparse.ArgumentParser) -> None:
    """Add the flags shared by the pipeline-driven subcommands.

    Args:
        parser: The subcommand parser to extend.
    """
    parser.add_argument("--pipeline", help="path to the pipeline YAML file")
    parser.add_argument("--harness-overlay", type=Path, metavar="PATH")
    parser.add_argument(
        "--input",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help="set a declared input; repeatable",
    )
    parser.add_argument(
        "--repo",
        default=None,
        help="working directory the run executes against (default: cwd)",
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="validate and print prompts, run nothing"
    )
    parser.add_argument(
        "--show-prompts",
        action="store_true",
        help="print full prompts with --dry-run",
    )
    parser.add_argument("--resume", action="store_true", help="continue a saved run")
    parser.add_argument(
        "--from-step", default=None, metavar="STEP", help="resume at STEP"
    )
    parser.add_argument(
        "--fresh", action="store_true", help="archive the run directory and start over"
    )
    parser.add_argument("--replan", action="store_true", help="re-decide the map")
    parser.add_argument(
        "--customize-harness",
        action="store_true",
        help="choose each stage's harness before the job starts",
    )
    parser.add_argument(
        "--reset-rotation",
        action="store_true",
        help="delete this pipeline's rotation file and exit",
    )
    parser.add_argument(
        "--mark-done",
        nargs=2,
        default=None,
        metavar=("STEP", "SIGNAL"),
        help="record STEP as finished with SIGNAL and advance without invoking "
        "any harness",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="with --mark-done, allow advancing past a max_rounds loop cap",
    )
    parser.add_argument(
        "--audit-ledger",
        action="store_true",
        help="report ledger authority gaps without changing files",
    )
    parser.add_argument(
        "--migrate-ledger",
        action="store_true",
        help="backfill deterministic ledger task pointers",
    )
    parser.add_argument(
        "--repin-head",
        action="store_true",
        help="re-point every ledger entry's commit at the current commit",
    )
    parser.add_argument(
        "--repin-reason", default=None, metavar="TEXT", help="why the commit moved"
    )
    parser.add_argument(
        "--hooks-override",
        default=None,
        metavar="PATH",
        help="host-local hook override file to read instead of the default",
    )


def main(argv: list[str] | None = None) -> int:
    """Run the command line.

    Args:
        argv: The argument list, defaulting to the process's own.

    Returns:
        The process exit code.
    """
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "version", False):
        emit({"glide": version()})
        return EXIT_OK
    if not args.command:
        parser.error("a command is required; see --help")
    if args.command == "fuzz":
        from glide.fuzz import run_fuzz

        return run_fuzz(args.trials)
    if args.command == "autoexit":
        from glide.autoexit import run_autoexit

        return run_autoexit()
    if args.command == "nudgecheck":
        from glide.nudgecheck import run_nudgecheck

        return run_nudgecheck()
    if args.command == "check-workers":
        from glide.workercheck import check_workers

        if not args.pipeline:
            return missing_pipeline("glide check-workers")
        report = check_workers(Path(args.pipeline))
        emit(report)
        return EXIT_OK if report["ok"] else 1
    if args.command == "doctor":
        return _doctor(args)
    if args.command == "selftest":
        return _selftest(args)
    if getattr(args, "customize_harness", False) and any(
        getattr(args, name, False) for name in _NO_JOB_FLAGS
    ):
        parser.error(
            "--customize-harness applies only to a run that starts harnesses: not "
            "with --mark-done, --reset-rotation, --audit-ledger, --migrate-ledger, "
            "--repin-head, or the subcommands fuzz, autoexit, nudgecheck, selftest, "
            "doctor or check-workers"
        )
    return _run(args)


def _run(args: argparse.Namespace) -> int:
    """Run, or dry-run, one pipeline.

    Args:
        args: The parsed arguments.

    Returns:
        The process exit code.
    """
    if not args.pipeline:
        return missing_pipeline("glide run")
    run = build_run(args)
    if run is None:
        return EXIT_CONFIG
    if args.reset_rotation and not args.dry_run:
        path = reset_rotation(run.state_dir, run.rotation_key)
        emit({"reset_rotation": path.name, "reset": True})
        return EXIT_OK
    return execute(run, args, dry_run=args.dry_run)


def build_run(args: argparse.Namespace) -> Run | None:
    """Build a run from the command line, reporting any config error.

    Args:
        args: The parsed arguments.

    Returns:
        The run, or ``None`` when a config error was already reported on stdout.
    """
    try:
        pipe = load_pipeline(Path(args.pipeline))
        repo = Path(args.repo).resolve() if args.repo else Path.cwd()
        inputs = resolve_inputs(pipe.inputs, parse_inputs(args.input))
        require_paths(pipe.inputs, inputs, repo)
        run_dir = resolve_run_dir(pipe, repo, inputs, getattr(args, "fresh", False))
        override = getattr(args, "hooks_override", None)
        hooks = resolve_hooks(pipe.hooks, Path(override) if override else None)
        explicit = getattr(args, "harness_overlay", None)
        overlay_path = resolve_overlay(pipe.path, explicit)
        overlay = overlay_for(pipe, overlay_path)
        return Run(
            pipe,
            repo,
            inputs,
            run_dir,
            state_dir(run_dir, pipe.state_dir, repo),
            rotation_key_for(Path(args.pipeline).resolve()),
            hooks,
            overlay=overlay,
            overlay_path=overlay_path,
            overlay_source="explicit" if explicit is not None else "sibling",
        )
    except Fail as err:
        emit(config_error_payload(err))
        return None


def _selftest(args: argparse.Namespace) -> int:
    """Run the static harness checks.

    Args:
        args: The parsed arguments.

    Returns:
        The process exit code.
    """
    from glide.selftest import run_selftest

    if not args.pipeline:
        return missing_pipeline("glide selftest")
    run = build_run(args)
    if run is None:
        return EXIT_CONFIG
    return run_selftest(run, live=args.live)


def _doctor(args: argparse.Namespace) -> int:
    """Report which harness CLIs a pipeline's stages need, and whether they exist.

    Args:
        args: The parsed arguments.

    Returns:
        The report or config-error exit code.
    """
    from glide.selftest import run_doctor

    if not args.pipeline:
        return missing_pipeline("glide doctor")
    try:
        pipe = load_pipeline(Path(args.pipeline))
        return run_doctor(pipe, getattr(args, "harness_overlay", None))
    except Fail as err:
        emit(config_error_payload(err))
        return EXIT_CONFIG


__all__: list[str] = ["build_parser", "build_run", "main"]
