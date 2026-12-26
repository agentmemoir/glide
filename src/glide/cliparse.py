# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Output conventions and small parsers shared by every subcommand.

**stdout is always machine-readable JSON; operator prose goes to stderr.** That
split is what lets a host script parse a result without scraping human text, and
it is why the harness plan, the resume notice, and the step banner are stderr,
while every idle warning goes to the run's ``reminders.log``.

The one exception is ``--help``: command-line convention puts usage text on
stdout, and a reader who asked for it is the one reading. A *refusal*, by
contrast, is an outcome like any other, so a usage error writes a payload here
through :class:`PayloadParser`.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, NoReturn

from glide.errors import Aborted, Fail, HookFailure
from glide.refusal import RefusedStart

# The exit codes, in one place so every subcommand agrees on them.
EXIT_OK = 0
EXIT_TERMINAL = 1
EXIT_CONFIG = 2
EXIT_INTERRUPTED = 130


def emit(payload: Any) -> None:
    """Print a machine-readable result to stdout.

    Args:
        payload: The JSON-serialisable result.
    """
    print(json.dumps(payload, indent=2))


def note(text: str) -> None:
    """Print an operator-facing line to stderr.

    Args:
        text: The line.
    """
    print(text, file=sys.stderr, flush=True)


class PayloadParser(argparse.ArgumentParser):
    """A parser whose refusal is a payload, not only a sentence.

    argparse writes usage to stderr and exits ``2`` on a usage error. That is the
    same exit code and the same class of failure as a bad pipeline, so a script
    that parses stdout must not find an empty stream here. The usage text still
    goes to stderr, where the person reading it expects it.
    """

    def error(self, message: str) -> NoReturn:
        """Report a usage error on both streams, then exit as argparse does.

        Args:
            message: The usage error, in argparse's own words.

        Raises:
            SystemExit: Always, with the config-error exit code.
        """
        self.print_usage(sys.stderr)
        note(f"{self.prog}: error: {message}")
        emit({"state": "config_error", "error": message})
        raise SystemExit(EXIT_CONFIG)


def add_pipeline_flags(parser: argparse.ArgumentParser) -> None:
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


def missing_pipeline(prefix: str) -> int:
    """Report an absent ``--pipeline`` as a payload.

    The four pipeline-driven commands all take ``--pipeline`` as an optional flag
    and check it themselves, so all four answer the same way rather than three of
    them answering with a sentence and one with argparse's usage text.

    Args:
        prefix: The command as the operator typed it, for example ``glide run``.

    Returns:
        The config-error exit code, for the caller to return.
    """
    error = Fail(f"{prefix}: --pipeline is required")
    note(str(error))
    emit(config_error_payload(error))
    return EXIT_CONFIG


def parse_inputs(pairs: list[str]) -> dict[str, str]:
    """Parse ``KEY=VALUE`` command-line pairs.

    Args:
        pairs: The raw ``--input`` values.

    Returns:
        Name to raw value. Values stay strings here; each input's declared type
        converts them, so the conversion rule lives with the declaration.

    Raises:
        Fail: A pair has no ``=``.
    """
    parsed: dict[str, str] = {}
    for item in pairs:
        if "=" not in item:
            raise Fail(f"--input needs KEY=VALUE, got {item!r}")
        key, value = item.split("=", 1)
        parsed[key.strip()] = value
    return parsed


def version() -> str:
    """Return the installed version of the distribution that owns this command.

    The distribution name is not the import name. The import package is ``glide``
    while the distribution that carries it is named separately, so neither can be
    assumed from the other, and asking for the import name silently reports
    ``unknown`` on a clean install. The console script is the stable identity:
    whatever the distribution is called, it is the one that installs ``glide``.
    The script must point back into this package, so another tool that happens to
    install a command also named ``glide`` is not mistaken for this one.

    Returns:
        The version string, or ``"unknown"`` when no installed distribution owns
        this command, as in an uninstalled source tree.
    """
    from importlib.metadata import distributions

    for dist in distributions():
        for entry in dist.entry_points:
            if (
                entry.group == "console_scripts"
                and entry.name == "glide"
                and entry.value.startswith("glide.")
            ):
                return dist.version
    return "unknown"


def config_error_payload(error: Exception) -> dict[str, Any]:
    """Build the machine-readable payload for a config error.

    A hook failure names the lifecycle point and the hook's own exit status,
    because "a hook failed" without either is not actionable. A declined harness
    plan reports ``aborted`` instead, since nothing ran and nothing was claimed.

    Args:
        error: The raised exception.

    Returns:
        The payload.
    """
    if isinstance(error, Aborted):
        return {"state": "aborted", "reason": str(error)}
    payload: dict[str, Any] = {"state": "config_error", "error": str(error)}
    # A refused start keeps the failure it wraps, so a refused hook still names itself.
    hook: BaseException | None = (
        error.__cause__ if isinstance(error, RefusedStart) else error
    )
    if isinstance(hook, HookFailure):
        payload["hook_point"] = hook.point
        payload["hook_exit"] = hook.exit_code
    return payload


def interrupted_payload(run_dir: Path, hooks: list[dict[str, Any]]) -> dict[str, Any]:
    """Build the payload for an operator interrupt.

    Args:
        run_dir: The run directory.
        hooks: The hook records the run kept, the interrupt hook's among them.

    Returns:
        The payload, naming the resume file so the operator can continue, and the
        hooks that ran.
    """
    return {
        "state": "interrupted",
        "resume": str(run_dir / "resume.json"),
        "hooks": hooks,
    }


__all__ = [
    "EXIT_CONFIG",
    "EXIT_INTERRUPTED",
    "EXIT_OK",
    "EXIT_TERMINAL",
    "PayloadParser",
    "add_pipeline_flags",
    "config_error_payload",
    "emit",
    "interrupted_payload",
    "missing_pipeline",
    "note",
    "parse_inputs",
    "version",
]
