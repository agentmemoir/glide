# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""One PATH-aware harness lookup, and the seam that injects it.

Source: ``glide/harness/registry.py``, ``glide/runharness.py``. The shared
lookup prepends the harness install directories to PATH and then looks the
binary up, so an availability check sees the PATH the harness would run under.
The ``lookup`` parameter of the run's plan methods is the seam that decides
availability instead, and the round-boundary re-read honours it.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from builders import HARNESS_A, HARNESS_B, write_stage
from conftest import run_for
from glide.errors import Fail
from glide.harness.registry import harness_lookup
from glide.plan import plan_harnesses, save_plan
from steps import one_step


def found(name: str) -> str:
    """Report every stub binary as installed."""
    return f"/stub/{name}"


def only_agy(name: str) -> str | None:
    """Report only the ``agy`` binary as installed."""
    return "/stub/agy" if name == "agy" else None


def none_installed(name: str) -> None:
    """Report every binary as missing."""


class TestSharedLookup:
    """The shared lookup finds a CLI the way the harness would run it."""

    def test_it_finds_a_cli_only_the_install_directory_names(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A CLI under ``~/.opencode/bin`` is found although PATH does not name it."""
        home = tmp_path / "home"
        install = home / ".opencode" / "bin"
        install.mkdir(parents=True)
        stub = install / "opencode"
        stub.write_text("#!/bin/sh\nexit 0\n")
        stub.chmod(0o755)
        if not os.access(stub, os.X_OK):
            pytest.skip("this host's temporary storage refuses execution")
        monkeypatch.setenv("HOME", str(home))
        monkeypatch.setenv("PATH", "/usr/bin:/bin")
        assert harness_lookup("opencode") == str(stub)

    def test_it_does_not_duplicate_the_install_directory(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Two lookups leave one copy of each install directory on PATH."""
        home = tmp_path / "home"
        home.mkdir()
        monkeypatch.setenv("HOME", str(home))
        monkeypatch.setenv("PATH", "/usr/bin:/bin")
        harness_lookup("opencode")
        once = os.environ["PATH"]
        harness_lookup("opencode")
        assert os.environ["PATH"] == once
        assert once.split(os.pathsep).count(f"{home}/.opencode/bin") == 1


class TestInjectedLookup:
    """The plan methods take the lookup that decides availability."""

    def _two_harness_run(self, build: Any) -> Any:
        """Return a run over a step that rotates between two harnesses.

        Args:
            build: The pipeline-builder fixture.

        Returns:
            The run.
        """
        path = build({"s": one_step()})
        write_stage(
            path.parent / "stages",
            "s.md",
            harnesses=[HARNESS_A, HARNESS_B],
            placeholders=["X"],
        )
        return run_for(path)

    def _saved_run(self, build: Any) -> Any:
        """Return a run whose harness map is decided and saved.

        Args:
            build: The pipeline-builder fixture.

        Returns:
            The run, with its map on disk and in memory.
        """
        run = self._two_harness_run(build)
        plan, _changed = plan_harnesses(run, lookup=found)
        save_plan(run.run_dir, plan)
        run.plan = plan
        run.mark_plan_stat()
        return run

    def _edit_the_saved_harness(self, run: Any, harness: str) -> None:
        """Point the saved map at another harness, as an owner edit does.

        Args:
            run: The run whose saved map is edited.
            harness: The harness id the map now names.
        """
        path = run.run_dir / "harnesses.json"
        record = json.loads(path.read_text())
        record["steps"]["s"]["harness"] = harness
        path.write_text(json.dumps(record))

    def test_ensure_plan_builds_the_map_from_the_injected_lookup(
        self, build: Any
    ) -> None:
        """A run with no map takes its harness from the injected lookup."""
        run = self._two_harness_run(build)
        plan = run.ensure_plan(lookup=only_agy)
        assert plan["steps"]["s"]["harness"] == HARNESS_B
        assert plan["steps"]["s"]["skipped"] == [
            {"harness": HARNESS_A, "missing_binary": "opencode"}
        ]

    def test_the_round_boundary_re_read_follows_the_injected_lookup(
        self, build: Any
    ) -> None:
        """The re-read derives the entry from the injected lookup's report."""
        run = self._saved_run(build)
        self._edit_the_saved_harness(run, HARNESS_B)
        run.refresh_plan("s", lookup=only_agy)
        entry = run.plan["steps"]["s"]
        assert entry["harness"] == HARNESS_B
        assert entry["index"] == 1
        assert [option["available"] for option in entry["options"]] == [False, True]

    def test_the_round_boundary_re_read_stops_on_the_injected_lookup(
        self, build: Any
    ) -> None:
        """A harness the injected lookup calls missing stops the re-read."""
        run = self._saved_run(build)
        self._edit_the_saved_harness(run, HARNESS_B)
        with pytest.raises(Fail, match=r"install agy"):
            run.refresh_plan("s", lookup=none_installed)
