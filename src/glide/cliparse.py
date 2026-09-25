# Copyright 2026 Agent Memoir Developers (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Output conventions and small parsers shared by every subcommand.

**stdout is always machine-readable JSON; operator prose goes to stderr.** That
split is what lets a host script parse a result without scraping human text, and
it is why the harness plan, the resume notice, and every idle warning are stderr.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from glide.errors import Aborted, Fail, HookFailure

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
    """Return the installed package version.

    Returns:
        The version string, or ``"unknown"`` when running from an uninstalled
        source tree where the metadata is not present.
    """
    from importlib.metadata import PackageNotFoundError
    from importlib.metadata import version as installed

    try:
        return installed("glide")
    except PackageNotFoundError:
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
    if isinstance(error, HookFailure):
        payload["hook_point"] = error.point
        payload["hook_exit"] = error.exit_code
    return payload


def interrupted_payload(run_dir: Path) -> dict[str, Any]:
    """Build the payload for an operator interrupt.

    Args:
        run_dir: The run directory.

    Returns:
        The payload, naming the resume file so the operator can continue.
    """
    return {"state": "interrupted", "resume": str(run_dir / "resume.json")}


__all__ = [
    "EXIT_CONFIG",
    "EXIT_INTERRUPTED",
    "EXIT_OK",
    "EXIT_TERMINAL",
    "config_error_payload",
    "emit",
    "interrupted_payload",
    "note",
    "parse_inputs",
    "version",
]
