# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The probes name what a host refuses, and a host that allows it gets no denial.

Source: hostprobe.py. The tests that open a pty or list processes are skipped on a
host that refuses them, so the probes must report each refusal and no other.
"""

from __future__ import annotations

import errno
import pty
import subprocess

import pytest

import hostprobe


def test_a_host_that_refuses_pty_devices_is_reported(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A refused pty open is named as a denial of pty devices."""

    def refused() -> tuple[int, int]:
        raise OSError(errno.EPERM, "Operation not permitted")

    monkeypatch.setattr(pty, "openpty", refused)
    reason = hostprobe.pty_denial()
    assert reason is not None
    assert "opening pty devices" in reason


def test_a_host_that_refuses_ps_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    """A ps that cannot start is named as a denial of process listing."""

    def refused(*_args: object, **_kwargs: object) -> subprocess.CompletedProcess[str]:
        raise PermissionError(errno.EPERM, "Operation not permitted", "ps")

    monkeypatch.setattr(subprocess, "run", refused)
    reason = hostprobe.process_denial()
    assert reason is not None
    assert "listing processes" in reason


def test_a_ps_that_hides_this_process_is_reported(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A listing that omits this process is a denial, not an empty success."""

    def hides(*_args: object, **_kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess[str]([], 0, "1\n2\n", "")

    monkeypatch.setattr(subprocess, "run", hides)
    reason = hostprobe.process_denial()
    assert reason is not None
    assert "does not show this process" in reason
