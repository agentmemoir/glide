# Copyright 2026 Agent Memoir Developers (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Tests for the record a run keeps about the hooks that ran.

Source: ``glide/hooks.py`` and ``glide/hookrun.py``.

This is what makes a host-local override *visible* rather than silent: the
record names the point, the command, a hash of it, and which declaration won.
Without it, a run whose behaviour differed between two machines would leave no
trace at all.
"""

from __future__ import annotations

from pathlib import Path

from conftest import hook_script
from glide.hookrun import HookRecord, run_hook
from glide.hooks import SOURCE_OVERRIDE, SOURCE_PIPELINE, command_hash, resolve_hooks


class TestRecording:
    """What the run's own record keeps about the hooks that ran."""

    def test_a_record_names_the_point_and_command(self) -> None:
        """Without these, a run's hook behaviour is not reconstructible."""
        record = HookRecord(
            point="pre_run",
            command=["claim.sh", "--now"],
            command_sha256=command_hash(("claim.sh", "--now")),
            source=SOURCE_PIPELINE,
            exit_code=0,
        ).as_json()
        assert record["point"] == "pre_run"
        assert record["command"] == ["claim.sh", "--now"]

    def test_the_hash_distinguishes_different_commands(self) -> None:
        """The hash is what makes an override visible after the fact.

        Source: hooks.py, "The hash is what makes a host-local override *visible*
        after the fact: the record shows that the command that ran differs from the
        one the pipeline declared."
        """
        assert command_hash(("a",)) != command_hash(("b",))
        assert command_hash(("a", "b")) != command_hash(("ab",))

    def test_the_hash_is_stable(self) -> None:
        """Two runs of the same pipeline must record the same hash."""
        assert command_hash(("claim.sh",)) == command_hash(("claim.sh",))

    def test_the_source_is_recorded(self, hooks_dir: Path, tmp_path: Path) -> None:
        """Which declaration won is the thing an operator needs to know."""
        hook_script(hooks_dir / "ok.sh", "exit 0")
        override = tmp_path / "hooks.toml"
        override.write_text(f'[hooks]\npre_run = ["{hooks_dir / "ok.sh"}"]\n')
        hooks = resolve_hooks({"pre_run": ["declared.sh"]}, override)
        record = run_hook(hooks, "pre_run", {}, cwd=tmp_path)
        assert record.as_json()["source"] == SOURCE_OVERRIDE
