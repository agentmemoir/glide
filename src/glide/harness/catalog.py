# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Static model checks against a CLI's own ``<binary> models`` listing.

Some CLIs print the models they serve, so a declared model can be validated for
free: no session, no inference. This is the *generic* form. A CLI whose catalog
is a different command, or that can only be checked by a probe, overrides its
provider's ``model_check`` instead — :mod:`glide.harness.providers.cmd` is the
worked example.

Only a CLI whose ``--help`` or docs show a ``models`` subcommand may use this
form: a CLI that takes a prompt argument reads an unknown word as a prompt.

The check fails open. A listing that is unavailable or unreadable is reported as
*skipped*, never as a failure, because reporting an environment gap as red output
is how a real failure gets missed.
"""

from __future__ import annotations

import subprocess

from glide.procgroup import run_bounded

# Every listing is bounded so a hung CLI cannot hold the check open.
LISTING_TIMEOUT_S = 120


def listing_check(
    binary: str, model: str, timeout: float = LISTING_TIMEOUT_S
) -> tuple[bool | None, str]:
    """Check a model against a CLI's ``<binary> models`` catalog listing.

    Args:
        binary: The CLI executable whose ``models`` subcommand lists models.
        model: The qualified model to look for.
        timeout: Seconds to wait for the listing.

    Returns:
        ``(ok, detail)``, with ``None`` when the catalog is unavailable.
    """
    try:
        result = run_bounded([binary, "models"], timeout)
    except (OSError, subprocess.SubprocessError):
        return None, f"{binary} model catalog unavailable"
    if result.returncode != 0:
        return None, f"{binary} model catalog unavailable"
    needle = model.rsplit("/", 1)[-1]
    found = needle.lower() in result.stdout.decode(errors="replace").lower()
    return found, f"slug in {binary} models" if found else f"{needle} missing"


__all__ = ["LISTING_TIMEOUT_S", "listing_check"]
