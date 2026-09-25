# Copyright 2026 Agent Memoir Developers (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Tests for durable rotation and the per-run harness plan.

Source: ``glide/rotation.py``, ``glide/plan.py``, ``glide/planentry.py``, and
``glide/planprompt.py``.

Every test here pins a *fail-closed* rule. Both files hold the only durable record
of which model ran, and the failure mode they share is a silent one: state that
resets looks exactly like state that was never written, and a model that repeats
without a record is the confusion the whole mechanism exists to prevent.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from glide.errors import Fail
from glide.rotation import (
    load_rotation,
    merge_counts,
    reset_rotation,
    rotation_file,
    rotation_key_for,
    save_rotation,
    state_dir,
)


@pytest.fixture
def state(tmp_path: Path) -> Path:
    """Return a state directory.

    Args:
        tmp_path: The per-test temp directory.

    Returns:
        The state directory, created.
    """
    path = tmp_path / "state"
    path.mkdir()
    return path


class TestRotationKeys:
    """Rotation is per pipeline *file*, not per file stem."""

    def test_same_stem_different_paths_get_different_keys(self) -> None:
        """Two workflows that happen to share a stem must rotate independently."""
        first = rotation_key_for(Path("/one/place/default.yaml"))
        second = rotation_key_for(Path("/other/place/default.yaml"))
        assert first != second

    def test_the_same_path_gets_a_stable_key(self) -> None:
        """The key must survive a re-run, or alternation never happens."""
        path = Path("/one/place/default.yaml")
        assert rotation_key_for(path) == rotation_key_for(path)

    def test_the_key_names_the_pipeline(self) -> None:
        """A readable prefix makes the state directory diagnosable by eye."""
        assert rotation_key_for(Path("/x/default.yaml")).startswith("default-")


class TestRotationIsFailClosed:
    """A missing file starts at zero; anything present but wrong stops the run."""

    def test_missing_file_starts_at_zero(self, state: Path) -> None:
        """Nothing recorded yet is a normal state, not a failure."""
        assert load_rotation(state, "rk") == {}

    def test_counts_round_trip(self, state: Path) -> None:
        """The normal write-then-read path."""
        save_rotation(state, "rk", {"s": 3})
        assert load_rotation(state, "rk") == {"s": 3}

    def test_corrupt_file_stops_the_run(self, state: Path) -> None:
        """Silently resetting to zero would repeat a model with no record."""
        rotation_file(state, "rk").write_text("{not json")
        with pytest.raises(Fail, match="does not parse"):
            load_rotation(state, "rk")

    def test_non_mapping_file_stops_the_run(self, state: Path) -> None:
        """A list has no step ids, so there is nothing to count."""
        rotation_file(state, "rk").write_text("[1, 2, 3]")
        with pytest.raises(Fail, match="not a mapping"):
            load_rotation(state, "rk")

    @pytest.mark.parametrize(
        ("value", "label"),
        [(-1, "negative"), ("one", "non-integer"), (1.5, "float"), (None, "null")],
    )
    def test_bad_count_stops_the_run(self, state: Path, value: Any, label: str) -> None:
        """Each of these would otherwise become a counter the engine trusts."""
        rotation_file(state, "rk").write_text(json.dumps({"s": value}))
        with pytest.raises(Fail, match="invalid count"):
            load_rotation(state, "rk")

    def test_bool_count_stops_the_run(self, state: Path) -> None:
        """``bool`` is an ``int`` subclass, so ``True`` would pass an int check.

        Source: rotation.py, "``bool`` is an ``int`` subclass in Python, so
        ``True`` would otherwise pass an integer check and become the counter
        ``1``." Without this, a corrupted file becomes a real offset.
        """
        rotation_file(state, "rk").write_text(json.dumps({"s": True}))
        with pytest.raises(Fail, match="invalid count"):
            load_rotation(state, "rk")

    def test_write_failure_fails_the_completion(self, state: Path) -> None:
        """Continuing without durable state would repeat the same model.

        Source: rotation.py, "A write failure fails the completion instead of
        warning, because rotation is what makes the next run pick a different
        model."
        """
        state.mkdir(exist_ok=True)
        state.chmod(0o500)
        try:
            with pytest.raises(Fail, match="cannot write"):
                save_rotation(state, "rk", {"s": 1})
        finally:
            state.chmod(0o700)

    def test_reset_is_explicit(self, state: Path) -> None:
        """Rotation restarts at zero only when an operator says so."""
        save_rotation(state, "rk", {"s": 4})
        path = reset_rotation(state, "rk")
        assert not path.exists()
        assert load_rotation(state, "rk") == {}

    def test_reset_on_a_missing_file_is_harmless(self, state: Path) -> None:
        """A reset of nothing is still a reset."""
        assert not reset_rotation(state, "absent").exists()


class TestRotationMerge:
    """A resume must never rewind rotation."""

    def test_larger_count_wins(self) -> None:
        """The durable file beating a stale resume state is the normal case."""
        assert merge_counts({"s": 5}, {"s": 1}) == {"s": 5}

    def test_a_larger_resume_count_wins_too(self) -> None:
        """Symmetric: a resume state ahead of the file must not be discarded."""
        assert merge_counts({"s": 1}, {"s": 5}) == {"s": 5}

    def test_unusable_counts_are_ignored(self) -> None:
        """A corrupt resume entry must not become an offset."""
        assert merge_counts({"s": 2}, {"s": -1}) == {"s": 2}
        assert merge_counts({"s": 2}, {"s": True}) == {"s": 2}
        assert merge_counts({"s": 2}, {"s": "x"}) == {"s": 2}

    def test_a_step_missing_from_one_side_is_kept(self) -> None:
        """Merging must not drop a step the other side knows about."""
        assert merge_counts({"s": 1}, {"t": 1}) == {"s": 1, "t": 1}


class TestStateDir:
    """Where cross-run state lives, and why it is not in a home directory."""

    def test_declared_path_resolves_against_the_repo(self, tmp_path: Path) -> None:
        """A bare relative path must not land wherever the process happened to be.

        Source: rotation.py, "A bare relative path would otherwise land wherever
        the process happened to be, and two runs from different directories would
        then silently share one rotation file."
        """
        got = state_dir(tmp_path / "runs" / "r1", "state", tmp_path)
        assert got == tmp_path / "state"

    def test_absolute_declared_path_is_kept(self, tmp_path: Path) -> None:
        """An absolute path says exactly where it means."""
        assert state_dir(tmp_path / "r1", "/var/lib/glide", tmp_path) == Path(
            "/var/lib/glide"
        )

    def test_undeclared_falls_back_to_the_run_parent(self, tmp_path: Path) -> None:
        """The default keeps engine state beside the run it belongs to."""
        assert state_dir(tmp_path / "runs" / "r1", None) == tmp_path / "runs"

    def test_state_is_never_placed_in_a_home_directory(self, tmp_path: Path) -> None:
        """The engine keeps no registry of its own; state travels with the project.

        Source: the extraction proposal, "The engine keeps no persisted state of
        its own." A home-directory registry would make the same commit behave
        differently on two machines with no diff and no ledger entry.
        """
        got = state_dir(tmp_path / "runs" / "r1", None)
        assert str(got).startswith(str(tmp_path))
