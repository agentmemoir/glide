# Copyright 2026 Agent Memoir Developers (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Tests for the stage file and the bindings that feed it.

Split from ``test_pipeline_format.py``: the stage file is a separate format
with its own rules, and the two are read and changed independently.

Source for the rules: ``glide/stage.py``, ``glide/render.py``, and
``glide/stepcheck.py``. Each test names the rule it pins. Most of these exist
because the *opposite* would waste a whole step: an unbound placeholder ships
literal ``{{BRACES}}`` to a coding agent, and nobody notices until the agent
acts on the braces.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from builders import HARNESS_A, HARNESS_B, Builder, write_stage
from glide.errors import Fail
from glide.pipeline import load, validate
from glide.stage import load_stage
from steps import minimal_pipeline, one_step


class TestStageFrontmatter:
    """The stage file's own format."""

    def test_missing_frontmatter_is_refused(self, tmp_path: Path) -> None:
        """A file with no frontmatter has no harness list, so it cannot run."""
        path = tmp_path / "s.md"
        path.write_text("Just a prompt, no frontmatter.\n")
        with pytest.raises(Fail, match="missing frontmatter"):
            load_stage(path)

    def test_unknown_stage_key_is_refused(self, tmp_path: Path) -> None:
        """Same rule as the pipeline's: a typo means a setting not in force."""
        path = tmp_path / "s.md"
        write_stage(tmp_path, "s.md", placeholders=["X"])
        path.write_text(path.read_text().replace("name: fixture", "nmae: fixture"))
        with pytest.raises(Fail, match="unknown stage key"):
            load_stage(path)

    def test_missing_display_name_is_refused(self, tmp_path: Path) -> None:
        """Every harness id needs a display name beside the harness list.

        Source: stage.py, "A missing display name is refused rather than
        defaulted, because the name is what every rendered prompt and every
        completion record shows."
        """
        write_stage(tmp_path, "s.md", placeholders=["X"])
        text = (tmp_path / "s.md").read_text()
        (tmp_path / "s.md").write_text(
            text.replace(f"  '{HARNESS_A}': 'Alpha One'\n", "")
        )
        with pytest.raises(Fail, match="harness_names"):
            load_stage(tmp_path / "s.md")

    def test_a_harness_missing_only_its_own_name_is_refused(
        self, tmp_path: Path
    ) -> None:
        """The other harness's name must not cover this one.

        Source: stage.py, "every harness id needs its display name beside the
        harness list" — the check is per harness, not per file.
        """
        write_stage(
            tmp_path, "s.md", harnesses=[HARNESS_A, HARNESS_B], placeholders=["X"]
        )
        text = (tmp_path / "s.md").read_text()
        (tmp_path / "s.md").write_text(
            text.replace("  'agy:beta/model-two': 'Beta Two'\n", "")
        )
        with pytest.raises(Fail, match="has no display name"):
            load_stage(tmp_path / "s.md")

    def test_unknown_cli_is_refused(self, tmp_path: Path) -> None:
        """A CLI with no adapter would fail at launch, after the run started."""
        (tmp_path / "s.md").write_text(
            "---\nname: s\nharness: ['nosuchcli:model']\n"
            "harness_names:\n  'nosuchcli:model': 'Nope'\n"
            "placeholders:\n  X: x\n---\nDo {{X}}.\n"
        )
        with pytest.raises(Fail, match="unknown harness cli"):
            load_stage(tmp_path / "s.md")

    def test_malformed_harness_id_is_refused(self, tmp_path: Path) -> None:
        """A bare word with no colon is not a harness reference."""
        (tmp_path / "s.md").write_text(
            "---\nname: s\nharness: ['justamodel']\n"
            "harness_names:\n  'justamodel': 'Nope'\n"
            "placeholders:\n  X: x\n---\nDo {{X}}.\n"
        )
        with pytest.raises(Fail, match="harness must be"):
            load_stage(tmp_path / "s.md")

    def test_placeholders_must_be_a_mapping(self, tmp_path: Path) -> None:
        """A list of placeholder names carries no descriptions and no check."""
        write_stage(tmp_path, "s.md", placeholders=["X"])
        (tmp_path / "s.md").write_text(
            (tmp_path / "s.md")
            .read_text()
            .replace("placeholders:\n  X: a placeholder", "placeholders: [X]")
        )
        with pytest.raises(Fail, match="placeholders must be a mapping"):
            load_stage(tmp_path / "s.md")

    def test_unmapped_harness_falls_back_to_the_raw_id(self, tmp_path: Path) -> None:
        """A ledger written by an older pipeline must stay readable for forensics.

        Source: runharness.py, "A ledger written by an older pipeline may name a
        harness no current stage lists. That record must stay readable for
        forensics, so an unmapped id falls back to the raw identifier."
        """
        write_stage(tmp_path, "s.md", placeholders=["X"])
        stage = load_stage(tmp_path / "s.md")
        assert stage.display_name("mystery_cli:whatever") == "mystery_cli:whatever"

    def test_harness_list_is_normalised(self, tmp_path: Path) -> None:
        """A single harness may be written bare; rotation treats them alike."""
        (tmp_path / "s.md").write_text(
            "---\n"
            "name: s\n"
            f"harness: '{HARNESS_A}'\n"
            "harness_names:\n"
            f"  '{HARNESS_A}': 'Alpha One'\n"
            "placeholders:\n  X: x\n"
            "---\n"
            "Do {{X}}.\n"
        )
        assert load_stage(tmp_path / "s.md").harnesses == (HARNESS_A,)


class TestBindingAgreement:
    """A step's bindings and its stage's placeholders must agree exactly."""

    def test_unbound_placeholder_is_refused(self, build: Builder) -> None:
        """An unbound placeholder ships literal ``{{BRACES}}`` to an agent.

        Source: glide.md, "unbound or over-bound placeholders" is a validation
        error precisely because the alternative is invisible until the agent acts
        on the braces.
        """
        path = build({"s": one_step()})
        write_stage(path.parent / "stages", "s.md", placeholders=["X", "Y"])
        with pytest.raises(Fail, match=r"unbound placeholders \['Y'\]"):
            load(path)

    def test_binding_for_an_undeclared_placeholder_is_refused(
        self, build: Builder
    ) -> None:
        """The mirror case: the pipeline binds something the stage never declared."""
        path = build(
            {"s": one_step(bindings={"X": "work", "Z": "other"}, stage="stages/s.md")}
        )
        write_stage(path.parent / "stages", "s.md", placeholders=["X"])
        with pytest.raises(Fail, match=r"bindings for undeclared \['Z'\]"):
            load(path)

    def test_undeclared_body_token_is_refused(self, build: Builder) -> None:
        """A token in the body with no declaration is a typo that reaches the agent."""
        path = build({"s": one_step()})
        stage = path.parent / "stages" / "s.md"
        stage.write_text(stage.read_text().replace("{{X}}", "{{X}} and {{TYPO}}"))
        with pytest.raises(Fail, match="body tokens not in placeholders"):
            load(path)

    def test_harness_may_not_be_declared(self, tmp_path: Path) -> None:
        """A stage must not pin the model, or rotation is silently disabled."""
        (tmp_path / "stages").mkdir()
        (tmp_path / "stages" / "s.md").write_text(
            "---\n"
            "name: s\n"
            f"harness: ['{HARNESS_A}']\n"
            "harness_names:\n"
            f"  '{HARNESS_A}': 'A'\n"
            "placeholders:\n"
            "  X: x\n"
            "  harness: pinned by the stage\n"
            "---\n"
            "Do {{X}} on {{harness}}.\n"
        )
        with pytest.raises(Fail, match="harness is engine-provided"):
            validate(minimal_pipeline(), tmp_path)

    def test_harness_may_not_be_bound(self, build: Builder) -> None:
        """Nor may the pipeline bind it, for the same reason."""
        path = build({"s": one_step(bindings={"X": "work", "harness": "pinned"})})
        with pytest.raises(Fail, match="harness is engine-provided"):
            load(path)

    def test_harness_token_needs_no_binding(self, build: Builder) -> None:
        """``{{harness}}`` resolves per invocation with no declaration at all."""
        pipe = load(build({"s": one_step()}))
        assert "harness" not in pipe.stages["s"].placeholders


class TestBindingSources:
    """A binding names where its text comes from."""

    def test_output_source_must_resolve(self, build: Builder) -> None:
        """A source naming a step that does not exist renders an empty string."""
        path = build({"s": one_step(bindings={"X": {"output": "ghost"}})})
        with pytest.raises(Fail, match="output step resolves nowhere"):
            load(path)

    def test_task_source_must_resolve(self, build: Builder) -> None:
        """Same for a task reference."""
        path = build({"s": one_step(bindings={"X": {"task": "ghost"}})})
        with pytest.raises(Fail, match="task step resolves nowhere"):
            load(path)

    def test_two_source_kinds_in_one_binding_are_refused(self, build: Builder) -> None:
        """A binding with two sources is ambiguous, not additive."""
        path = build(
            {"s": one_step(bindings={"X": {"output": "s", "prev_output": True}})}
        )
        with pytest.raises(Fail, match="unknown source"):
            load(path)

    def test_sep_without_join_is_refused(self, build: Builder) -> None:
        """A separator on a single source is a mistake, not a no-op."""
        path = build({"s": one_step(bindings={"X": {"output": "s", "sep": "\n"}})})
        with pytest.raises(Fail, match="unknown source"):
            load(path)

    def test_empty_join_is_refused(self, build: Builder) -> None:
        """A join of nothing would render an empty placeholder."""
        path = build({"s": one_step(bindings={"X": {"join": []}})})
        with pytest.raises(Fail, match="join needs a non-empty list"):
            load(path)
