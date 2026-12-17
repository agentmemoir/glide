# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Make a terminating signal take the same path as Ctrl-C.

``docs/hooks.md`` says ``on_interrupt`` runs on Ctrl-C or a signal. Ctrl-C raises
``KeyboardInterrupt``, which the runner turns into the interrupt record. A
``SIGTERM`` or ``SIGHUP`` (a kill, or a closed terminal) would otherwise end the
process by its default action, and the run would stop without that record.

While a live run holds its lock, these two signals raise the same exception, so
the interrupt path is the same for each. The exit code is the Ctrl-C one.
"""

from __future__ import annotations

import contextlib
import signal
import threading
from collections.abc import Generator
from types import FrameType

#: The signals that end a run from outside, besides Ctrl-C (SIGINT).
TERMINATING = (signal.SIGTERM, signal.SIGHUP)


def _interrupt(_signum: int, _frame: FrameType | None) -> None:
    """Raise the exception the interrupt path already handles.

    Args:
        _signum: The signal that arrived.
        _frame: The interrupted frame.

    Raises:
        KeyboardInterrupt: Always.
    """
    raise KeyboardInterrupt


@contextlib.contextmanager
def interrupt_on_signals() -> Generator[None]:
    """Route the terminating signals to KeyboardInterrupt for the block.

    Signal handlers can be set only from the main thread, so from any other
    thread the block runs unchanged. The previous handlers are restored on exit.

    Yields:
        Nothing, while the handlers are in place.
    """
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    previous = {sig: signal.getsignal(sig) for sig in TERMINATING}
    for sig in TERMINATING:
        signal.signal(sig, _interrupt)
    try:
        yield
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, signal.SIG_DFL if handler is None else handler)


__all__ = ["TERMINATING", "interrupt_on_signals"]
