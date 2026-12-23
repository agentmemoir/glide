# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Tests for the pipeline file's own rules.

Source: ``glide/pipeline.py``. Each test names the rule it pins. Most exist
because the *opposite* would waste a whole step: an edge into nothing stops the
run mid-flight, and an unbound placeholder ships literal ``{{BRACES}}`` to a
coding agent that nobody notices until it acts on them.

The stage file's rules live in ``test_stage_format.py``; the input block's in
``test_inputs.py``.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from builders import write_stage
from glide.errors import Fail
from glide.pipeline import load, validate
from steps import edge_step, minimal_pipeline, one_step, without

Builder = Callable[..., Path]


class TestStagePathsResolveFromThePipeline:
    """The rule that lets the engine require no layout at all."""

    def test_stage_path_resolves_relative_to_the_pipeline(self, build: Builder) -> None:
        """A stage path is relative to the pipeline file's own directory.

        Source: glide.md, "the stage path resolves **relative to the pipeline
        file's directory**". This is the constraint that makes any directory
        layout work.
        """
        path = build({"s": one_step()})
        pipe = load(path)
        assert pipe.stage_path("s") == (path.parent / "stages" / "s.md").resolve()

    def test_stage_may_live_anywhere_relative_to_the_pipeline(
        self, tmp_path: Path
    ) -> None:
        """Nothing requires a particular directory name, in either direction.

        Source: glide.md, "The engine must not require ``pipelines/``,
        ``stages/``, or ``workers/`` — or any other directory names."
        """
        root = tmp_path / "any-shape-at-all"
        (root / "a" / "b" / "c").mkdir(parents=True)
        (root / "zzz").mkdir()
        write_stage(root / "zzz", "s.md", placeholders=["X"])
        (root / "a" / "b" / "c" / "p.yaml").write_text(
            "version: 1\n"
            "run_dir: 'run'\n"
            "inputs: {}\n"
            "start: s\n"
            "ends: ['completed']\n"
            "steps:\n"
            "  s:\n"
            "    stage: '../../../zzz/s.md'\n"
            "    record_as: 'S'\n"
            "    bindings: {X: 'work'}\n"
            "    end: 'completed'\n"
        )
        assert load(root / "a" / "b" / "c" / "p.yaml").stage_path("s").name == "s.md"

    def test_absolute_stage_path_is_accepted(self, tmp_path: Path) -> None:
        """An absolute stage path resolves as given, not against the pipeline."""
        stage = write_stage(tmp_path, "elsewhere.md", placeholders=["X"])
        (tmp_path / "p.yaml").write_text(
            "version: 1\n"
            "run_dir: 'run'\n"
            "inputs: {}\n"
            "start: s\n"
            "ends: ['completed']\n"
            "steps:\n"
            "  s:\n"
            f"    stage: {str(stage)!r}\n"
            "    record_as: 'S'\n"
            "    bindings: {X: 'work'}\n"
            "    end: 'completed'\n"
        )
        assert load(tmp_path / "p.yaml").stage_path("s") == stage.resolve()


class TestPipelineValidation:
    """Strict validation, and each rule it exists for."""

    def test_missing_stage_file_is_refused(self, tmp_path: Path) -> None:
        """A step pointing at a file that is not there stops before any run."""
        (tmp_path / "stages").mkdir()
        with pytest.raises(Fail, match="stage file missing"):
            validate(minimal_pipeline(), tmp_path)

    def test_unknown_top_level_key_is_refused(self, build: Builder) -> None:
        """An unknown key is a typo, and a typo means a setting not in force."""
        path = build({"s": one_step()}, extra="surprise: true\n")
        with pytest.raises(Fail, match="unknown pipeline key 'surprise'"):
            load(path)

    def test_unknown_step_key_is_refused(self, build: Builder) -> None:
        """Same rule one level down."""
        path = build({"s": one_step(surprise=1)})
        with pytest.raises(Fail, match="unknown key 'surprise'"):
            load(path)

    def test_unsupported_version_is_refused(self, build: Builder) -> None:
        """A version this engine does not implement must not be guessed at."""
        path = build({"s": one_step()})
        text = path.read_text().replace("version: 1", "version: 2")
        path.write_text(text)
        with pytest.raises(Fail, match="unsupported pipeline version"):
            load(path)

    @pytest.mark.parametrize("missing", ["run_dir", "inputs", "start", "ends", "steps"])
    def test_each_required_key_is_required(self, tmp_path: Path, missing: str) -> None:
        """Every required top-level key is genuinely required.

        Built as a mapping and handed straight to ``validate``, so the only thing
        under test is the engine's rule.
        """
        (tmp_path / "stages").mkdir()
        write_stage(tmp_path / "stages", "s.md", placeholders=["X"])
        mapping = minimal_pipeline()
        del mapping[missing]
        with pytest.raises(Fail, match=f"missing '{missing}'"):
            validate(mapping, tmp_path)

    def test_start_must_resolve_to_a_step(self, build: Builder) -> None:
        """A start step that does not exist leaves the run with nowhere to begin."""
        path = build({"s": one_step()}, start="nope")
        with pytest.raises(Fail, match="start 'nope' resolves to no step"):
            load(path)

    def test_end_state_may_not_collide_with_a_step(self, build: Builder) -> None:
        """A collision makes an edge ambiguous: is it a step or a state?"""
        path = build({"s": one_step()}, ends=["s", "completed"])
        with pytest.raises(Fail, match="collides with a step id"):
            load(path)

    def test_both_when_and_end_is_refused(self, build: Builder) -> None:
        """Both means ambiguous routing, so it is refused.

        Source: glide.md, "a step with neither or both of when/end".
        """
        path = build({"s": one_step(when={"S_DONE": "s"})})
        with pytest.raises(Fail, match="needs exactly one of when/end"):
            load(path)

    def test_neither_when_nor_end_is_refused(self, build: Builder) -> None:
        """Neither means the step has no way to route, so it is refused."""
        with pytest.raises(Fail, match="needs exactly one of when/end"):
            load(build({"s": without(one_step(), "end")}))

    def test_end_must_be_a_declared_state(self, build: Builder) -> None:
        """An end state outside ``ends`` would never be recognised as terminal."""
        path = build({"s": one_step(end="elsewhere")}, ends=["completed"])
        with pytest.raises(Fail, match="not in ends"):
            load(path)

    def test_edge_target_must_resolve(self, build: Builder) -> None:
        """An edge into nothing stops the run mid-flight with no explanation."""
        path = build({"s": edge_step(S_DONE="nowhere")})
        with pytest.raises(Fail, match="resolves nowhere"):
            load(path)

    @pytest.mark.parametrize("key", ["skip_when_empty", "on_exhausted"])
    def test_optional_targets_must_resolve(self, build: Builder, key: str) -> None:
        """Both optional routing targets are edges too, and are checked as ones."""
        path = build({"s": one_step(**{key: "nowhere"})})
        with pytest.raises(Fail, match="resolves nowhere"):
            load(path)

    @pytest.mark.parametrize("target", [["review"], {"to": "review"}])
    def test_edge_target_must_not_be_unhashable(
        self, build: Builder, target: Any
    ) -> None:
        """A list or mapping target is refused as a config error, not a TypeError.

        Source: glide/stepcheck.py, check_target. The membership test on an
        unhashable target raised past the config-error handler, so stdout held
        no JSON payload.
        """
        path = build({"s": edge_step(S_DONE=target)})
        with pytest.raises(Fail, match="resolves nowhere"):
            load(path)

    @pytest.mark.parametrize("source", [{"output": ["s"]}, {"task": {"s": 1}}])
    def test_binding_source_step_must_not_be_unhashable(
        self, build: Builder, source: Any
    ) -> None:
        """A list or mapping step name in a binding source is a config error.

        Source: glide/stepcheck.py, check_source.
        """
        path = build({"s": one_step(bindings={"X": source})})
        with pytest.raises(Fail, match="resolves nowhere"):
            load(path)

    def test_start_must_not_be_unhashable(self, tmp_path: Path) -> None:
        """A list start is refused as a config error, not a TypeError.

        Source: glide/pipeline.py, validate.
        """
        with pytest.raises(Fail, match="resolves to no step"):
            validate(minimal_pipeline(start=["s"]), tmp_path)

    @pytest.mark.parametrize("rounds", [0, -1, "3", 1.5, True])
    def test_max_rounds_must_be_a_positive_int(
        self, build: Builder, rounds: Any
    ) -> None:
        """A cap of zero would fail the first round; a bool is not a count.

        Source: rotation.py, "``bool`` is an ``int`` subclass in Python, so
        ``True`` would otherwise pass an integer check and become the counter
        ``1``." The same reasoning applies here.
        """
        path = build({"s": one_step(max_rounds=rounds)})
        with pytest.raises(Fail, match="max_rounds must be a positive int"):
            load(path)

    def test_snapshot_needs_exactly_from_and_to(self, build: Builder) -> None:
        """A snapshot with one half silently copies nothing."""
        path = build({"s": one_step(snapshot={"from": "a.json"})})
        with pytest.raises(Fail, match="snapshot needs exactly from/to"):
            load(path)

    @pytest.mark.parametrize(
        "snapshot",
        [["from", "to"], 5, [["from"], "to"]],
        ids=["list-of-keys", "scalar", "unhashable-item"],
    )
    def test_snapshot_must_be_a_mapping(self, build: Builder, snapshot: Any) -> None:
        """A list with the right words passed the key check, then crashed the run.

        ``set(["from", "to"])`` equals ``{"from", "to"}``, so a YAML list
        passed validation; the first live step then indexed it with a string and
        died with a TypeError. A scalar, or a list holding an unhashable item,
        made the ``set()`` call itself raise.
        """
        path = build({"s": one_step(snapshot=snapshot)})
        with pytest.raises(Fail, match="snapshot needs exactly from/to"):
            load(path)

    def test_snapshot_paths_must_be_strings(self, build: Builder) -> None:
        """A non-string path reached ``Path()`` at run time and raised a TypeError."""
        path = build({"s": one_step(snapshot={"from": 5, "to": "x.json"})})
        with pytest.raises(Fail, match="snapshot needs exactly from/to"):
            load(path)

    @pytest.mark.parametrize("key", ["require_file", "record_as"])
    @pytest.mark.parametrize("value", [["a.json"], 5, ""])
    def test_a_name_must_be_a_non_empty_string(
        self, build: Builder, key: str, value: Any
    ) -> None:
        """A list or number passed the load, then broke the step at run time.

        Source: glide/stepcheck.py, check_paths.
        """
        path = build({"s": one_step(**{key: value})})
        with pytest.raises(Fail, match=f"step s: {key} must be a non-empty string"):
            load(path)

    def test_default_rounds_must_be_positive(self, build: Builder) -> None:
        """The pipeline-wide round cap is validated like a step's."""
        path = build({"s": one_step()})
        path.write_text(
            path.read_text().replace("version: 1", "version: 1\ndefault_rounds: 0")
        )
        with pytest.raises(Fail, match="default_rounds must be a positive int"):
            load(path)
