# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A terminating signal during a live run takes the Ctrl-C path.

Source: interruptsig.py. docs/hooks.md promises on_interrupt "on Ctrl-C or a
signal", and a SIGTERM or SIGHUP used to end the process without that record.
"""

from __future__ import annotations

import os
import signal
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from glide import runner_app
from glide.interruptsig import TERMINATING, interrupt_on_signals


def _wait_for_delivery() -> None:
    """Give the signal a bounded window to arrive, so a missed handler fails."""
    for _ in range(200):
        time.sleep(0.01)


@pytest.mark.parametrize("sig", TERMINATING)
def test_a_terminating_signal_raises_keyboard_interrupt(sig: signal.Signals) -> None:
    """The block sees KeyboardInterrupt, and the old handler is restored after."""
    before = signal.getsignal(sig)
    with pytest.raises(KeyboardInterrupt), interrupt_on_signals():
        os.kill(os.getpid(), sig)
        _wait_for_delivery()
    assert signal.getsignal(sig) == before


def test_a_signal_during_a_live_run_runs_on_interrupt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A SIGTERM while the run writes ends it through on_interrupt, with exit 130.

    If no handler is installed the fake write fails the test instead of sending
    the signal, so a missing handler cannot kill the test process.
    """
    fired: list[Any] = []

    def write(run: object, args: object) -> int:
        if signal.getsignal(signal.SIGTERM) in (signal.SIG_DFL, None):
            pytest.fail("no handler is installed for SIGTERM during a live run")
        os.kill(os.getpid(), signal.SIGTERM)
        _wait_for_delivery()
        return 0

    monkeypatch.setattr(runner_app, "_write", write)

    def interrupted(run: Any, best_effort: bool = False) -> None:
        fired.append(run)

    monkeypatch.setattr(runner_app, "on_interrupt", interrupted)

    def no_hooks() -> list[Any]:
        return []

    run: Any = SimpleNamespace(run_dir=tmp_path, hook_records=no_hooks)
    args = SimpleNamespace(audit_ledger=False, migrate_ledger=False)
    code = runner_app.execute(run, args)
    assert fired == [run]
    assert code == runner_app.EXIT_INTERRUPTED
