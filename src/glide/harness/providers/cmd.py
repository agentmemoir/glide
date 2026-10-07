# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The Command Code (``cmd``) provider.

Never ``-p``: a headless run would exit before writing its signal. ``--trust``
skips the project trust prompt, ``--yolo`` auto-approves permissions, and the
pointer is the positional initial message so it comes last. Sessions are launched
with a unique ``-n`` display name so their transcript can be found by name
afterwards.

Command Code is the one adapter that can reject a bad ``(model, effort)`` pair on
its own, before any inference, so the pair is checked twice, both times for free:
statically against ``cmd --list-models``, and by a local-only probe that resolves
the pair exactly as a real invocation would and is then refused at the transport.
Nothing is sent, no session starts, and no tokens are spent. The probe **fails
open on purpose**: if the CLI's output is unrecognisable — a reworded refusal, a
timeout, a missing binary — the step proceeds, because the CLI's own
pre-inference rejection is still the backstop.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

from glide.harness.provider import HarnessProvider, HarnessRef, Launch, LaunchRequest
from glide.harness.usage import Usage

# Command Code's binary, named once because its model-catalog probe and its live
# probe both invoke it directly.
CMD_BINARY = "cmd"


# Model rows in `cmd --list-models`: an id column padded to the description.
# Section headings ("Open Source") use a single space, so they do not match.
CMD_ROW_RE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._:/+-]*)\s{2,}\S")

# Ids containing a colon cannot be written as a harness id: the only colon a
# harness id may contain is the one separating the cli word from the model. Such
# an id is dropped rather than offered as an option that could never be used.
# Checking for a *trailing* colon instead would miss `vendor/model:free`, which is
# the shape the catalog actually prints.
_UNUSABLE_ID_MARKER = ":"

# The bullet the catalog prints in its header line.
_HEADER_BULLET = "·"

# A section heading that marks its rows as headless-only. A stage entry naming
# one of these would be refused at launch, so it must not validate here.
_HEADLESS_MARKER = "headless only"

# Strings the CLI uses to refuse a pair it cannot honour. Matched
# case-insensitively against combined stdout and stderr.
CMD_PROBE_REJECTIONS = (
    "unknown model",
    "has no adjustable reasoning effort",
    'unknown effort "',
)

# The phrase a *resolved* pair prints before the transport refuses it. Its
# presence means the pair was accepted, which is the answer we wanted.
CMD_LOCAL_ONLY_REFUSAL = "local-only mode"

# Every probe is bounded. A hung CLI must not hold the run open.
CMD_PROBE_TIMEOUT_S = 120

# One probe result per pair: a remedy loop re-invokes the same step, and the
# pair cannot change mid-run.
_PROBE_CACHE: dict[tuple[str, str | None], str | None] = {}


def _first_text_line(text: str, limit: int = 200) -> str:
    """Return the first non-empty line of some CLI output, trimmed.

    Args:
        text: Combined stdout and stderr.
        limit: Maximum characters kept.

    Returns:
        The line, or ``""`` when there is none.
    """
    for line in (text or "").splitlines():
        if line.strip():
            return line.strip()[:limit]
    return ""


def cmd_catalog_ids(text: str) -> set[str]:
    """Parse model ids out of one ``cmd --list-models`` listing.

    Rows are lowercased before comparison because the listing lowercases them
    while the catalog itself spells some mixed-case; the CLI accepts either
    spelling, so matching is case-insensitive.

    Args:
        text: The listing's stdout.

    Returns:
        The lowercased ids the catalog offers for interactive use.
    """
    ids: set[str] = set()
    headless_only = False
    for line in (text or "").splitlines():
        if _HEADER_BULLET in line:
            continue
        match = CMD_ROW_RE.match(line)
        if match:
            model_id = match.group(1)
            usable = _UNUSABLE_ID_MARKER not in model_id
            if usable and not headless_only:
                ids.add(model_id.lower())
            continue
        stripped = line.strip()
        if stripped:
            headless_only = _HEADLESS_MARKER in stripped.lower()
    return ids


def cmd_catalog_models() -> set[str] | None:
    """Return the ids ``cmd --list-models`` advertises.

    Returns:
        The ids, or ``None`` when the catalog command is itself unavailable —
        which callers report as *skipped*, never as a failure.
    """
    try:
        result = subprocess.run(
            [CMD_BINARY, "--list-models"],
            capture_output=True,
            text=True,
            timeout=CMD_PROBE_TIMEOUT_S,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    return cmd_catalog_ids(result.stdout)


def _cmd_probe(model: str, effort: str | None) -> str | None:
    """Resolve one pair with a local-only probe and return any rejection.

    Args:
        model: The qualified model.
        effort: The reasoning-effort level, or ``None``.

    Returns:
        The CLI's rejection line, or ``None`` when the pair resolved or the
        probe was inconclusive.
    """
    probe = [CMD_BINARY, "-p", "--no-session", "-m", model]
    if effort:
        probe += ["--effort", effort]
    probe.append("Reply with exactly: SELFTEST_OK")
    env = dict(os.environ, CMD_LOCAL_ONLY="1")
    try:
        result = subprocess.run(
            probe,
            capture_output=True,
            text=True,
            timeout=CMD_PROBE_TIMEOUT_S,
            env=env,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    out = f"{result.stdout}\n{result.stderr}"
    low = out.lower()
    if CMD_LOCAL_ONLY_REFUSAL in low:
        return None
    for marker in CMD_PROBE_REJECTIONS:
        if marker in low:
            return _first_text_line(out)
    return None


def cmd_probe_problem(model: str, effort: str | None) -> str | None:
    """Return Command Code's own rejection of one ``(model, effort)`` pair.

    Args:
        model: The qualified model.
        effort: The reasoning-effort level, or ``None``.

    Returns:
        The rejection line, or ``None`` when the pair resolves or the probe is
        inconclusive. An inconclusive probe cannot let a bad pair through: the
        CLI refuses an unknown model and an unsupported effort itself, before any
        inference.
    """
    key = (model, effort)
    if key not in _PROBE_CACHE:
        _PROBE_CACHE[key] = _cmd_probe(model, effort)
    return _PROBE_CACHE[key]


def cmd_catalog_check(model: str, effort: str | None) -> tuple[bool | None, str]:
    """Statically validate one Command Code model and effort, for free.

    Args:
        model: The qualified model.
        effort: The reasoning-effort level, or ``None``.

    Returns:
        ``(ok, detail)``. ``True`` when the model is listed and the effort
        resolves; ``False`` when the CLI rejects either; ``None`` when the
        catalog command is unavailable, which is reported as skipped.
    """
    models = cmd_catalog_models()
    if not models:
        return None, "cmd model catalog unavailable"
    problem = cmd_probe_problem(model, effort)
    if problem:
        return False, problem
    if model.lower() not in models:
        return False, f"{model} not in cmd --list-models"
    return True, "slug in cmd --list-models" + (" + effort resolves" if effort else "")


class CmdProvider(HarnessProvider):
    """Command Code: native catalog, local-only probe, JSONL transcripts."""

    cli = "cmd"
    binary = CMD_BINARY

    @property
    def auto_approves_permissions(self) -> bool:
        """cmd launches with ``--yolo``, so no dialog can appear."""
        return True

    @property
    def reads_usage(self) -> bool:
        """cmd keeps JSONL transcripts the engine can read."""
        return True

    def model_problem(self, model: str, effort: str | None) -> str | None:
        """Return the CLI's own rejection of a model/effort pair, for free."""
        return cmd_probe_problem(model, effort)

    def model_check(self, ref: HarnessRef) -> tuple[bool | None, str]:
        """Statically validate one cmd model and effort, for free."""
        return cmd_catalog_check(ref.qualified, ref.effort)

    def read_usage(
        self, cwd: Path, since: float, session_name: str | None = None
    ) -> Usage:
        """Read this step's cmd transcript spend."""
        from glide.harness.usage_read import read_cmd

        return read_cmd(cwd, since, session_name)

    def session_name(
        self, step_id: str, attempt: int, nonce: str | None, started: float
    ) -> str | None:
        """Return a unique display name for one cmd step attempt."""
        base = re.sub(r"[^A-Za-z0-9_-]+", "-", f"glide-{step_id}-r{attempt}")
        suffix = nonce[:8] if nonce else str(int(started))
        suffix = re.sub(r"[^A-Za-z0-9_-]+", "-", suffix).strip("-") or "x"
        return f"{base}-{suffix}"[:64]

    def probe_command(self, ref: HarnessRef) -> list[str] | None:
        """Command Code's headless ``-p`` form, for a live probe."""
        cmd = [CMD_BINARY, "-p", "--yolo", "--skip-onboarding", "--no-session"]
        if ref.qualified != "auto":
            cmd += ["-m", ref.qualified]
        if ref.effort:
            cmd += ["--effort", ref.effort]
        return cmd

    def launch(self, ref: HarnessRef, request: LaunchRequest) -> Launch:
        """Build the interactive Command Code command."""
        cmd = ["cmd", "--trust", "--yolo", "--skip-onboarding", "-m", ref.qualified]
        if ref.effort:
            cmd += ["--effort", ref.effort]
        if request.session_name:
            cmd += ["-n", request.session_name]
        return Launch(cmd=cmd + [request.pointer])


__all__ = [
    "CMD_BINARY",
    "CMD_LOCAL_ONLY_REFUSAL",
    "CMD_PROBE_REJECTIONS",
    "CMD_PROBE_TIMEOUT_S",
    "CMD_ROW_RE",
    "CmdProvider",
    "cmd_catalog_check",
    "cmd_catalog_ids",
    "cmd_catalog_models",
    "cmd_probe_problem",
]
