# Copyright 2026 Agent Memoir Developers (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Host policy belongs in hooks, never in the engine.

Split from ``test_no_host_leak.py`` when that file reached the 350-line
ceiling: content scans live there, engine-code policy scans live here.
"""

from __future__ import annotations

import re

import pytest

from test_no_host_leak import ALLOWLIST, HOST_POLICY, LAYOUT, ROOT, _lines, rel


class TestNoHostPolicyInCode:
    """Host policy belongs in hooks, never in the engine."""

    def test_engine_sources_carry_no_host_policy(self) -> None:
        """The engine's own modules must not have grown a host behaviour.

        Source: AGENTS.md, "Host policy in code. Phase selection, publication and
        sync, GitHub automation, reservation boards, phase-file checks, parked-phase
        floors. These enter through hooks, never as engine behavior."
        """
        hits = [
            f"{rel(path)}: {line.strip()}"
            for path in (ROOT / "src" / "glide").rglob("*.py")
            for line in _lines(path)
            if HOST_POLICY.search(line)
        ]
        assert not hits, "host policy in engine code:\n" + "\n".join(hits[:10])

    def test_the_engine_does_not_import_a_git_helper(self) -> None:
        """Publication and sync live behind a host hook, not in the engine."""
        hits = [
            f"{rel(path)}: {line.strip()}"
            for path in (ROOT / "src" / "glide").rglob("*.py")
            for line in _lines(path)
            if re.search(
                r"^\s*(import|from)\s+\S*(gitsync|phase_reservations|next_phase)", line
            )
        ]
        assert not hits, f"engine imports a host helper: {hits}"

    def test_no_directory_name_is_required_by_the_engine(self) -> None:
        """A hardcoded layout name in engine code would break the one constraint
        that makes the engine layout-agnostic.

        Source: glide.md, "No engine code, check, or test may hardcode a directory
        name. A check takes the path it needs as input and derives the rest from the
        pipeline."
        """
        hits = [
            f"{rel(path)}: {line.strip()}"
            for path in (ROOT / "src" / "glide").rglob("*.py")
            for line in _lines(path)
            if LAYOUT.search(line)
        ]
        assert not hits, "engine hardcodes a layout path:\n" + "\n".join(hits[:10])

    @pytest.mark.parametrize("name", sorted(str(p) for p in ALLOWLIST))
    def test_each_allowlisted_file_declares_the_rule(self, name: str) -> None:
        """Allowlisting a file must not allowlist a rule going missing.

        Each allowlisted file exists to *describe* a pattern, so it has to still
        describe it. If one stopped, the scan above would be scanning for
        something nobody had written down.

        The allowlist names this repository's own ``AGENTS.md``, which is
        machine-local and globally ignored rather than tracked. A fresh checkout
        does not have one, and there is no rule here for it to declare. The test
        skips with that reason rather than failing, and still checks the file on
        any checkout that has one.
        """
        path = ROOT / name
        if not path.is_file():
            pytest.skip(f"{name} is not present in this checkout")
        text = path.read_text()
        for marker in ("private/", "phase-", "token", "secret", "password"):
            assert marker in text, f"{name} no longer declares {marker!r}"
