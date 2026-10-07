# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Static model checks against a CLI's own ``<binary> models`` listing.

Some CLIs print the models they serve, so a declared model can be validated for
free: no session, no inference. This is the *generic* form. A CLI whose catalog
is a different command, or that can only be checked by a probe, overrides its
provider's ``model_check`` instead — :mod:`glide.harness.providers.cmd` is the
worked example.

The check fails open. A listing that is unavailable or unreadable is reported as
*skipped*, never as a failure, because reporting an environment gap as red output
is how a real failure gets missed.
"""

from __future__ import annotations

import subprocess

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
        result = subprocess.run(
            [binary, "models"],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None, f"{binary} model catalog unavailable"
    if result.returncode != 0:
        return None, f"{binary} model catalog unavailable"
    needle = model.rsplit("/", 1)[-1]
    found = needle.lower() in result.stdout.lower()
    return found, f"slug in {binary} models" if found else f"{needle} missing"


__all__ = ["LISTING_TIMEOUT_S", "listing_check"]
