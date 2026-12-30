# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A session's descriptors stay open until its forwarding loop has ended."""

from __future__ import annotations

import os
import subprocess
import sys
import threading

from ptyloop import end_session


class LateLoop(threading.Thread):
    """A loop that is still busy until someone waits for it to end."""

    def __init__(self, fd: int) -> None:
        """Watch one descriptor."""
        super().__init__(daemon=True)
        self.fd = fd
        self.waited_for = threading.Event()
        self.found_open = False

    def run(self) -> None:
        """Use the descriptor after the child is gone, as a loaded loop does."""
        self.waited_for.wait(10)
        os.fstat(self.fd)
        self.found_open = True

    def join(self, timeout: float | None = None) -> None:
        """Let the loop go on only once the caller waits for it."""
        self.waited_for.set()
        super().join(timeout)


def test_descriptors_are_closed_after_the_loop_has_ended() -> None:
    """A late loop never sees a number the next test can reuse."""
    read_fd, write_fd = os.pipe()
    proc = subprocess.Popen([sys.executable, "-c", "pass"])  # noqa: S603 - argv list, no shell
    loop = LateLoop(read_fd)
    loop.start()

    end_session(proc, loop, read_fd, write_fd)

    assert loop.found_open
    assert not loop.is_alive()
