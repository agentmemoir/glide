# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The bundled example must not name a host either.

The example ships in the public repository, so its text is public text. It is
the first thing a reader copies, which makes it the most likely place for a
host detail to leak back in.

Source: glide.md, "Examples are examples" -- the shape is one example among
many, and no engine code may special-case an example, its names, or its paths.
"""

from __future__ import annotations

from test_no_host_leak import (
    HOME_PATH,
    HOST_PATH,
    HOST_POLICY,
    PHASE,
    ROOT,
    lines,
    rel,
)


class TestExamplesAreGeneric:
    """The bundled example must not name a host either."""

    def test_the_example_declares_no_host_terms(self) -> None:
        """The example ships in the public repository, so it is public text."""
        example = ROOT / "examples"
        hits = [
            f"{rel(path)}: {line.strip()}"
            for path in example.rglob("*")
            if path.is_file()
            for line in lines(path)
            if HOST_PATH.search(line) or PHASE.search(line) or HOST_POLICY.search(line)
        ]
        assert not hits, "host term in the example:\n" + "\n".join(hits[:10])

    def test_the_example_uses_no_absolute_paths(self) -> None:
        """An example with a hardcoded path is an example nobody else can run."""
        hits = [
            f"{rel(path)}: {line.strip()}"
            for path in (ROOT / "examples").rglob("*")
            if path.is_file()
            for line in lines(path)
            if HOME_PATH.search(line) or HOST_PATH.search(line)
        ]
        assert not hits, "absolute path in the example:\n" + "\n".join(hits[:10])
