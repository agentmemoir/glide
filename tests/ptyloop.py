# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Closing a test session that runs the forwarding loop on a thread.

The loop reads descriptor numbers, not files. A descriptor closed while the loop
still runs is free for the next test, whose pipe can get the same number, and the
late loop then reads that test's data.
"""

from __future__ import annotations

import os
import subprocess
import threading

# A failure bound: the loop ends on its first poll after the child has exited.
JOIN_BOUND_S = 60.0


def end_session(
    proc: subprocess.Popen[bytes], thread: threading.Thread, *fds: int
) -> None:
    """Stop the child, wait for the loop to end, then close its descriptors.

    Args:
        proc: The attached child.
        thread: The thread driving the forwarding loop.
        fds: The descriptors the loop was given.
    """
    proc.kill()
    proc.wait()
    thread.join(JOIN_BOUND_S)
    assert not thread.is_alive(), "the forwarding loop outlived its child"
    for fd in fds:
        os.close(fd)
