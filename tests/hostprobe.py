# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Ask the host, by trying, whether a test may open a pty or list processes.

A host can refuse either one. A test that needs a refused capability is skipped
with the denial the probe found. A host that allows both runs every test as before.
"""

from __future__ import annotations

import os
import pty
import subprocess

import pytest

# How long the process listing may run before the probe reports it as denied.
PS_TIMEOUT_S = 30


def pty_denial() -> str | None:
    """Return what the host refuses about pty devices, or None when it opens one."""
    try:
        master, slave = pty.openpty()
    except OSError as err:
        return f"this host denies opening pty devices ({err})"
    os.close(master)
    os.close(slave)
    return None


def process_denial() -> str | None:
    """Return what the host refuses about process listing, or None if it allows it."""
    try:
        listing = subprocess.run(
            ["ps", "-A", "-o", "pid="],
            capture_output=True,
            text=True,
            check=False,
            timeout=PS_TIMEOUT_S,
        )
    except (OSError, subprocess.SubprocessError) as err:
        return f"this host denies listing processes ({err})"
    if listing.returncode != 0:
        return f"this host denies listing processes (ps exits {listing.returncode})"
    if str(os.getpid()) not in listing.stdout.split():
        return "this host denies listing processes (ps does not show this process)"
    return None


PTY_DENIAL = pty_denial()
PROCESS_DENIAL = process_denial()


def needs(denial: str | None) -> pytest.MarkDecorator:
    """Skip the test or class that needs a capability the host denies."""
    return pytest.mark.skipif(denial is not None, reason=denial or "")
