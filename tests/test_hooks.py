# Copyright 2026 Agent Memoir Developers (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Tests for the hook seam.

Source: ``glide/hooks.py``, ``glide/hookrun.py``, and ``glide/errors.py``.

glide knows nothing about any host. Everything a host needs to do — claim a unit
of work, sync a checkout, notify a chat, publish a result — enters here as an
external command at a named lifecycle point. Three properties make that seam safe,
and each is pinned below:

* **The point set is closed.** An unknown point is refused, because a typo in a
  point name would otherwise disable a gate silently.
* **A declared hook that is missing or fails stops the run at the point it
  gates.** Fail-closed, per point, with the failure effect fixed in the engine.
* **Every hook that ran is recorded**, with a hash of its command, so a
  host-local override is visible in the run's own record.

The hooks here are real shell scripts in a temp directory. Nothing is stubbed at
the boundary under test, and nothing leaves the machine.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from conftest import hook_script
from glide.errors import Fail
from glide.hooks import (
    GATING,
    LIFECYCLE_POINTS,
    RECORDED,
    SOURCE_OVERRIDE,
    SOURCE_PIPELINE,
    default_override_path,
    resolve_hooks,
)


@pytest.fixture
def hooks_dir(tmp_path: Path) -> Path:
    """Return a directory for hook scripts.

    Args:
        tmp_path: The per-test temp directory.

    Returns:
        The directory, created.
    """
    path = tmp_path / "hooks"
    path.mkdir()
    return path


class TestThePointSet:
    """The set of lifecycle points is closed."""

    def test_every_point_has_a_failure_effect(self) -> None:
        """A point with no declared effect could not be reasoned about."""
        assert set(LIFECYCLE_POINTS.values()) == {GATING, RECORDED}

    @pytest.mark.parametrize("point", sorted(LIFECYCLE_POINTS))
    def test_a_declared_point_is_accepted(self, point: str) -> None:
        """Each point in the closed set is a legal declaration."""
        assert resolve_hooks({point: ["true"]}).runs(point)

    def test_an_unknown_point_is_refused(self) -> None:
        """A typo would otherwise disable a gate silently.

        Source: hooks.py, "An unknown point is refused rather than ignored: a typo in
        a point name would otherwise disable a gate silently, which is the exact
        failure mode the closed set exists to prevent."
        """
        with pytest.raises(Fail, match="not a lifecycle point"):
            resolve_hooks({"pre_runn": ["true"]})

    def test_the_gating_points_are_the_ones_that_halt(self) -> None:
        """Which points gate is fixed by the engine, not chosen by the host.

        Source: hooks.py, "Which is which is fixed in ``LIFECYCLE_POINTS``, not
        chosen by the host."
        """
        assert LIFECYCLE_POINTS["pre_run"] == GATING
        assert LIFECYCLE_POINTS["pre_step"] == GATING
        assert LIFECYCLE_POINTS["post_step"] == GATING
        assert LIFECYCLE_POINTS["post_run"] == RECORDED
        assert LIFECYCLE_POINTS["on_blocked"] == RECORDED
        assert LIFECYCLE_POINTS["on_interrupt"] == RECORDED


class TestDeclarations:
    """How a hook is written down."""

    def test_a_bare_string_is_one_argument(self) -> None:
        """That is what a TOML author naturally writes."""
        assert resolve_hooks({"pre_run": "sync.sh"}).get("pre_run") == ("sync.sh",)

    def test_a_list_is_kept_in_order(self) -> None:
        """Argument order is the command's business, not the engine's."""
        assert resolve_hooks({"pre_run": ["a", "b", "c"]}).get("pre_run") == (
            "a",
            "b",
            "c",
        )

    def test_an_empty_list_is_a_declaration_not_an_absence(self) -> None:
        """Disabling a point for one run is a real choice, and must be recorded."""
        hooks = resolve_hooks({"pre_run": ["sync.sh"], "post_run": []})
        assert "post_run" in hooks.commands
        assert not hooks.runs("post_run")

    @pytest.mark.parametrize("bad", [["ok", ""], [""], 42, {"a": 1}])
    def test_a_malformed_declaration_is_refused(self, bad: object) -> None:
        """An empty argument would be a command the shell cannot run."""
        with pytest.raises(Fail, match="must be a string|empty argument"):
            resolve_hooks({"pre_run": bad})  # type: ignore[dict-item]


class TestOverrides:
    """The host-local override, and why it is not the source of truth."""

    def test_no_override_leaves_the_declaration_alone(self, tmp_path: Path) -> None:
        """The normal case."""
        hooks = resolve_hooks({"pre_run": ["a"]}, tmp_path / "absent.toml")
        assert hooks.get("pre_run") == ("a",)
        assert hooks.sources["pre_run"] == SOURCE_PIPELINE

    def test_an_override_replaces_one_point(
        self, tmp_path: Path, hooks_dir: Path
    ) -> None:
        """A server-only notify step is a genuine need."""
        hook_script(hooks_dir / "claim.sh", "exit 0")
        override = tmp_path / "hooks.toml"
        override.write_text('[hooks]\npre_run = ["claim.sh"]\n')
        hooks = resolve_hooks({"pre_run": ["a"], "post_run": ["b"]}, override)
        assert hooks.get("pre_run") == ("claim.sh",)
        assert hooks.sources["pre_run"] == SOURCE_OVERRIDE

    def test_an_override_leaves_other_points_alone(self, tmp_path: Path) -> None:
        """Only what it names changes."""
        override = tmp_path / "hooks.toml"
        override.write_text('[hooks]\npre_run = ["x"]\n')
        hooks = resolve_hooks({"pre_run": ["a"], "post_run": ["b"]}, override)
        assert hooks.get("post_run") == ("b",)

    def test_an_override_can_disable_a_point(self, tmp_path: Path) -> None:
        """A host may need a gate the pipeline declares off. It is recorded."""
        override = tmp_path / "hooks.toml"
        override.write_text("[hooks]\npost_run = []\n")
        hooks = resolve_hooks({"post_run": ["b"]}, override)
        assert not hooks.runs("post_run")
        assert hooks.sources["post_run"] == SOURCE_OVERRIDE

    def test_an_unknown_point_in_an_override_is_refused(self, tmp_path: Path) -> None:
        """The closed set binds the override file too."""
        override = tmp_path / "hooks.toml"
        override.write_text('[hooks]\npre_ru = ["x"]\n')
        with pytest.raises(Fail, match="not a lifecycle point"):
            resolve_hooks({}, override)

    def test_an_unparseable_override_is_refused(self, tmp_path: Path) -> None:
        """Silently ignoring it would run a different pipeline than the operator
        believes is in force."""
        override = tmp_path / "hooks.toml"
        override.write_text("this is not toml [[[")
        with pytest.raises(Fail, match="unusable"):
            resolve_hooks({}, override)

    def test_the_default_path_follows_xdg(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Resolved at call time, so a late ``XDG_CONFIG_HOME`` is honoured."""
        monkeypatch.setenv("XDG_CONFIG_HOME", "/somewhere/else")
        assert default_override_path() == Path("/somewhere/else/glide/hooks.toml")

    def test_the_default_path_falls_back_to_dot_config(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The XDG default when nothing is set."""
        monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
        assert default_override_path().parts[-2:] == ("glide", "hooks.toml")
