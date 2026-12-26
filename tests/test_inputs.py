# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Tests for the pipeline's declared inputs.

Source: ``glide/inputs.py``. Each test names the rule it pins. All of them exist
because the alternative is a prompt that renders ``None`` or the word ``seven``
where a number or a path was meant — a failure the agent cannot detect, and
neither can the operator reading its output.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from glide.errors import Fail
from glide.inputs import InputSpec, require_paths, resolve_inputs, validate_inputs


class TestInputSpecs:
    """A pipeline's ``inputs`` block, and the type each input converts to."""

    def test_bare_value_is_a_string_default(self) -> None:
        """The shorthand must keep working: most inputs are strings."""
        specs = validate_inputs({"task": "README.md"})
        assert specs["task"] == InputSpec(name="task", type="str", default="README.md")

    def test_declared_type_is_enforced(self) -> None:
        """An int input handed a word must stop, not format itself into a prompt."""
        specs = validate_inputs({"n": {"type": "int", "required": True}})
        with pytest.raises(Fail, match="needs an integer"):
            resolve_inputs(specs, {"n": "seven"})

    def test_int_input_converts(self) -> None:
        """A well-formed int input becomes an actual integer, not a string."""
        specs = validate_inputs({"n": {"type": "int", "required": True}})
        assert resolve_inputs(specs, {"n": "42"}) == {"n": 42}

    def test_required_input_must_be_supplied(self) -> None:
        """A missing required input would render ``None`` into every prompt."""
        specs = validate_inputs({"task": {"required": True}})
        with pytest.raises(Fail, match="missing required input 'task'"):
            resolve_inputs(specs, {})

    def test_default_is_used_when_none_supplied(self) -> None:
        """A default makes an input optional without hiding its type."""
        specs = validate_inputs({"rounds": {"type": "int", "default": 3}})
        assert resolve_inputs(specs, {}) == {"rounds": 3}

    def test_supplied_value_beats_the_default(self) -> None:
        """An override must win, and must still be converted."""
        specs = validate_inputs({"rounds": {"type": "int", "default": 3}})
        assert resolve_inputs(specs, {"rounds": "9"}) == {"rounds": 9}

    def test_unknown_input_is_refused(self) -> None:
        """A typo in ``--input`` would otherwise be silently ignored."""
        specs = validate_inputs({"task": "x"})
        with pytest.raises(Fail, match="unknown input 'tsak'"):
            resolve_inputs(specs, {"tsak": "y"})

    def test_unknown_spec_key_is_refused(self) -> None:
        """Same reasoning as everywhere else: a typo is a setting not in force."""
        with pytest.raises(Fail, match="unknown keys"):
            validate_inputs({"n": {"type": "int", "defualt": 3}})

    def test_unknown_type_is_refused(self) -> None:
        """An unrecognised type would be passed through unconverted."""
        with pytest.raises(Fail, match="type must be one of"):
            validate_inputs({"n": {"type": "float"}})

    def test_inputs_must_be_a_mapping(self) -> None:
        """A list of names carries no types, so nothing could be checked."""
        with pytest.raises(Fail, match="inputs must be a mapping"):
            validate_inputs(["task"])  # type: ignore[arg-type]

    def test_description_is_carried_through(self) -> None:
        """A declared description is documentation, and must survive validation."""
        specs = validate_inputs({"task": {"description": "what to do"}})
        assert specs["task"].description == "what to do"

    def test_empty_inputs_block_is_allowed(self) -> None:
        """A pipeline with no inputs is valid; it just has nothing to override."""
        assert validate_inputs({}) == {}


class TestRoundCap:
    """The pipeline-wide round cap for steps with no ``max_rounds``."""

    def test_positive_int_is_accepted(self) -> None:
        """The common case."""
        from glide.inputs import check_default_rounds

        assert check_default_rounds(3) == 3

    @pytest.mark.parametrize("bad", [0, -1, "3", 1.5, None, True])
    def test_anything_else_is_refused(self, bad: Any) -> None:
        """A cap of zero fails the first round; a bool is not a count.

        Source: rotation.py, "``bool`` is an ``int`` subclass in Python, so
        ``True`` would otherwise pass an integer check and become the counter
        ``1``". The same reasoning applies to every count the engine keeps.
        """
        from glide.inputs import check_default_rounds

        with pytest.raises(Fail, match="default_rounds must be a positive int"):
            check_default_rounds(bad)


class TestPathInputs:
    """A ``path`` input names a file under the repository root, checked before the run starts."""

    def test_missing_file_is_refused_and_named(self, tmp_path: Path) -> None:
        """A task file that does not exist must stop the run, and the error must name it."""
        specs = validate_inputs({"task": {"type": "path", "required": True}})
        resolved = resolve_inputs(specs, {"task": "TASK.md"})
        with pytest.raises(Fail, match="input 'task' names no file: 'TASK.md'"):
            require_paths(specs, resolved, tmp_path)

    def test_unreadable_folder_is_a_config_error(self, tmp_path: Path) -> None:
        """A path that cannot be examined stops with a message, not a traceback."""
        locked = tmp_path / "locked"
        locked.mkdir()
        specs = validate_inputs({"task": {"type": "path", "required": True}})
        resolved = resolve_inputs(specs, {"task": "locked/TASK.md"})
        locked.chmod(0)
        try:
            with pytest.raises(Fail, match="input 'task'"):
                require_paths(specs, resolved, tmp_path)
        finally:
            locked.chmod(0o700)

    def test_existing_file_is_accepted(self, tmp_path: Path) -> None:
        """A path that names a file under the repository root passes the check."""
        (tmp_path / "TASK.md").write_text("task\n", encoding="utf-8")
        specs = validate_inputs({"task": {"type": "path", "required": True}})
        resolved = resolve_inputs(specs, {"task": "TASK.md"})
        require_paths(specs, resolved, tmp_path)

    def test_string_input_is_not_checked(self, tmp_path: Path) -> None:
        """Only a path-typed input names a file, so a string input is left alone."""
        specs = validate_inputs({"label": "not-a-file"})
        require_paths(specs, resolve_inputs(specs, {}), tmp_path)
