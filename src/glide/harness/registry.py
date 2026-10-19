# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Harness identifiers, the CLIs they name, and availability.

A harness id is ``<cli>:<provider>/<model>[@<effort>]``. Provider and effort are
optional. The id is the *only* place a model is named in a pipeline, which is
what lets one stage rotate across several models without the engine or the
pipeline knowing anything about them.
"""

from __future__ import annotations

import os
import re
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from glide.errors import Fail
from glide.harness.provider import HarnessRef
from glide.harness.providers import PROVIDERS, provider_for

# Reasoning-effort levels every adapter accepts. A present but unknown level is
# a config error rather than a silent pass-through, because an unrecognised
# effort would otherwise reach the CLI as a typo and fail much later, mid-step.
EFFORTS = frozenset(
    {"none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra"}
)

# The CLIs the engine can drive, derived from the provider registry so the two
# cannot drift. A stage naming anything else is a config error at validation
# time, not a launch failure after the run has started.
KNOWN_CLIS = frozenset(provider.cli for provider in PROVIDERS)

# The shape a harness id must have, before the ':' split.
HARNESS_RE = re.compile(r"[a-z0-9_-]+:[^\s:]+")

# Install directories prepended to PATH so the availability check sees the same
# PATH the harness would run under.
_EXTRA_BIN_DIRS = (".local/bin", ".opencode/bin")


class Lookup(Protocol):
    """The ``shutil.which`` shape, injectable so tests need no real PATH."""

    def __call__(self, name: str) -> str | None: ...


def parse_harness(text: str) -> HarnessRef:
    """Parse ``<cli>:<provider>/<model>[@<effort>]``.

    Provider is the segment before the first ``/``; effort is the segment after
    the last ``@``. Both are optional, and both are ``None`` when absent. A
    present but unknown effort is a config error, as is an empty cli or model.

    Args:
        text: The harness id as written in a stage file.

    Returns:
        The parsed reference.

    Raises:
        Fail: The id is malformed or names an unknown effort.
    """
    want = "'<cli>:<provider>/<model>[@<effort>]' (provider and effort optional)"
    if ":" not in text:
        raise Fail(f"bad harness ref {text!r}: want {want}")
    cli, _, rest = text.partition(":")
    effort: str | None = None
    if "@" in rest:
        rest, _, tail = rest.rpartition("@")
        if tail not in EFFORTS:
            raise Fail(f"unknown effort {tail!r} in harness {text!r}")
        effort = tail
    provider: str | None
    if "/" in rest:
        provider, _, model = rest.partition("/")
        if not provider or not model:
            raise Fail(f"bad harness ref {text!r}: want {want}")
    else:
        provider, model = None, rest
    if not cli or not model:
        raise Fail(f"bad harness ref {text!r}: want {want}")
    if cli not in KNOWN_CLIS:
        raise Fail(f"unknown harness cli {cli!r} in {text!r}")
    return HarnessRef(cli=cli, provider=provider, model=model, effort=effort)


def validate_harness(text: str, context: str) -> HarnessRef:
    """Validate the shared harness syntax and effort rules with context."""
    if not HARNESS_RE.fullmatch(text):
        raise Fail(f"{context}: bad harness ref {text!r}")
    try:
        return parse_harness(text)
    except Fail as err:
        raise Fail(f"{context}: {err}") from None


def binary_for(harness: str) -> str:
    """Return the executable a harness id invokes.

    The mapping comes from the harness's provider, so it cannot drift from the
    provider's own ``binary``. A cli word with no provider falls back to itself,
    which keeps this total for every caller.

    Args:
        harness: A harness id, or just its cli word.

    Returns:
        The executable name to look for on PATH.
    """
    cli = harness.partition(":")[0]
    try:
        return provider_for(cli).binary
    except Fail:
        return cli


def is_harness_available(harness: str, lookup: Callable[[str], str | None]) -> bool:
    """True when the harness's CLI binary is on PATH.

    Availability is *binary presence only*. It deliberately ignores the model
    and the effort: the CLI reports a bad pair itself, before any inference, and
    that must stay a hard config error rather than becoming a silent skip. A
    catalog command that is itself unavailable likewise never marks a harness
    unavailable here.

    Args:
        harness: A harness id.
        lookup: The ``which`` implementation to use.

    Returns:
        Whether the binary was found.
    """
    return bool(lookup(binary_for(harness)))


def select_harness(
    harnesses: list[str], count: int, lookup: Callable[[str], str | None]
) -> int | None:
    """Pick the first available harness from a rotation offset, wrapping.

    Order is preserved from the offset. The caller consumes the slot *past* the
    skips, so a later run does not retry a head already known to be missing.

    Args:
        harnesses: The step's declared identifiers, in rotation order.
        count: The rotation offset to start from.
        lookup: The ``which`` implementation to use.

    Returns:
        The index of the first installed entry, or ``None`` when every entry's
        binary is missing. ``None`` is a fail-closed halt, never a fallback.
    """
    total = len(harnesses)
    for step in range(total):
        index = (count + step) % total
        if is_harness_available(harnesses[index], lookup):
            return index
    return None


def ensure_harness_path() -> None:
    """Prepend the harness install directories to PATH, idempotently.

    Applied before the availability check and before every invocation, so a
    skip is decided against the same PATH the harness would run under. A
    directory already present is not added twice.
    """
    home = str(Path.home())
    wanted = [str(Path(home) / name) for name in _EXTRA_BIN_DIRS]
    current = os.environ.get("PATH", "")
    parts = current.split(os.pathsep) if current else []
    missing = [entry for entry in wanted if entry not in parts]
    if missing:
        os.environ["PATH"] = (
            os.pathsep.join([*missing, current])
            if current
            else os.pathsep.join(missing)
        )


def default_lookup(name: str) -> str | None:
    """The real ``shutil.which``, the default for every availability check.

    Args:
        name: The executable name.

    Returns:
        Its absolute path, or ``None``.
    """
    return shutil.which(name)


def harness_lookup(name: str) -> str | None:
    """The PATH lookup every availability check uses.

    The install directories are prepended to PATH first, so the check sees the
    same PATH the harness would run under: a skip can never be decided against
    a PATH the harness would not have run under.

    Args:
        name: The executable name.

    Returns:
        Its absolute path, or ``None``.
    """
    ensure_harness_path()
    return default_lookup(name)


__all__ = [
    "EFFORTS",
    "HARNESS_RE",
    "KNOWN_CLIS",
    "Lookup",
    "binary_for",
    "default_lookup",
    "ensure_harness_path",
    "harness_lookup",
    "is_harness_available",
    "parse_harness",
    "validate_harness",
    "select_harness",
]
