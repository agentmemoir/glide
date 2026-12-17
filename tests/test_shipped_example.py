# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Tests mined from the shipped example's own declarations.

``glide.md`` sets the rule this file exists to satisfy: *"Tests come from the
legacy markdown."* A stage file is a document that **declares** things — the
signals it will emit, the sections it must contain, the log line it must write —
and each declaration is an assertion a test can enforce. A worker file declares
its slot headings. A pipeline file declares its routing.

Nothing here checks that the engine works; that is every other file. This checks
that the documents we ship still say what they say, because a stage file that
quietly stopped declaring its signals would produce runs that hang with no
explanation and no test failure.

The declarations are read *out of* the files, not duplicated here, so editing a
stage's signals and its test together is not required — and forgetting to is
caught.
"""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from glide.pipeline import load
from glide.routedecide import loop_exhausted
from glide.stage import load_stage
from glide.workercheck import REQUIRED_HEADINGS, check_workers

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples"
PIPELINE = EXAMPLE / "pipeline.yaml"

# The canonical form of a finish instruction, as every stage file spells it. The
# stage files declare the *wording*; this pins the shape that wording must have.
SIGNAL_LINE_RE = re.compile(
    r"^-\s+`(?P<word>[A-Z][A-Z0-9_]*)"
    r"(?::\s*(?P<arg><[^>]+>))?`$",
    re.MULTILINE,
)

# A log-line instruction: the stage must tell the agent where to write and how.
LOG_INSTRUCTION_RE = re.compile(
    r"last line of your run log|very last line of your run log", re.IGNORECASE
)

# A nonce instruction. Without it the agent cannot produce a usable signal.
NONCE_INSTRUCTION_RE = re.compile(r"nonce", re.IGNORECASE)

# A timeout rule. Unbounded commands have stalled runs before; the rule is stated
# in every stage file and in every worker file for the same reason.
TIMEOUT_RULE_RE = re.compile(r"timeout|gtimeout", re.IGNORECASE)


def stage_files() -> list[Path]:
    """Return every stage file the example pipeline declares.

    Returns:
        The stage paths, in pipeline order.
    """
    pipe = load(PIPELINE)
    return [pipe.stage_path(sid) for sid in pipe.steps]


class TestTheExamplePipeline:
    """What the example pipeline declares."""

    def test_it_validates(self) -> None:
        """The example is the first thing anyone runs, so it must load."""
        assert load(PIPELINE).start == "draft"

    def test_it_demonstrates_every_part_of_the_format(self) -> None:
        """An example that skips a feature teaches the format without it.

        Source: glide.md, the bundled shape is "one example among many" — but an
        example only earns that if it shows what the format can do.
        """
        pipe = load(PIPELINE)
        keys = {key for step in pipe.steps.values() for key in step}
        assert {"when", "end", "require_file", "skip_when_empty"} <= keys
        assert {"snapshot", "max_rounds", "on_exhausted"} <= keys

    def test_it_declares_a_state_directory(self) -> None:
        """Cross-run state must live with the project, never in a home directory."""
        assert load(PIPELINE).state_dir == "runs"

    def test_it_declares_lifecycle_hooks(self) -> None:
        """The hook seam is part of the format, so the example shows it."""
        hooks = load(PIPELINE).hooks
        assert set(hooks) <= {
            "pre_run",
            "pre_step",
            "post_step",
            "post_run",
            "on_blocked",
            "on_interrupt",
        }
        assert hooks  # at least one point is demonstrated


class TestStageDeclarations:
    """What each stage file declares about its own finish."""

    def test_every_stage_declares_at_least_one_signal(self) -> None:
        """A stage with no declared signal has told the engine nothing."""
        for path in stage_files():
            words = {
                match.group("word")
                for match in SIGNAL_LINE_RE.finditer(path.read_text())
            }
            assert words, f"{path.name} declares no finish signal"

    def test_every_declared_signal_is_routable(self) -> None:
        """A stage that declares a signal the pipeline does not route would hang.

        This is the assertion that catches a stage edited without its pipeline. An
        end step has no ``when`` map: its token is accepted by *shape*, so a
        ``*_DONE``/``_APPROVED``/``_REJECTED`` word is routable there by definition.
        """
        from glide.signals import END_TOKENS

        pipe = load(PIPELINE)
        routed: set[str] = set()
        for step in pipe.steps.values():
            routed |= set(step.get("when", {}))
        for path in stage_files():
            declared = {
                match.group("word")
                for match in SIGNAL_LINE_RE.finditer(path.read_text())
            }
            for word in declared:
                by_shape = word.endswith(END_TOKENS)
                assert word in routed or by_shape or word.endswith("BLOCKED"), (
                    f"{path.name} declares {word}, which the pipeline does not route"
                )

    def test_every_routed_signal_is_declared_by_its_stage(self) -> None:
        """The mirror image: a routed signal no stage will ever emit."""
        pipe = load(PIPELINE)
        for sid, step in pipe.steps.items():
            if "when" not in step:
                continue
            body = pipe.stage_path(sid).read_text()
            for signal in step["when"]:
                assert signal in body, (
                    f"step {sid} routes {signal} but its stage never declares it"
                )

    def test_every_stage_states_the_log_rule(self) -> None:
        """The signal is only real if it lands in the run log.

        Source: the engine's central rule, restated in every stage so the agent
        cannot get it wrong from memory.
        """
        for path in stage_files():
            assert LOG_INSTRUCTION_RE.search(path.read_text()), (
                f"{path.name} does not say where the signal goes"
            )

    def test_every_stage_states_the_nonce_rule(self) -> None:
        """Without the nonce the signal is ignored, and the step hangs."""
        for path in stage_files():
            assert NONCE_INSTRUCTION_RE.search(path.read_text()), (
                f"{path.name} does not mention the signal nonce"
            )

    def test_every_stage_states_the_timeout_rule(self) -> None:
        """An unbounded command has stalled this pipeline before.

        Source: the stage files, "A command with no timeout can hang for hours and
        stall the pipeline; nothing below you enforces a limit."
        """
        for path in stage_files():
            assert TIMEOUT_RULE_RE.search(path.read_text()), (
                f"{path.name} does not state a command-timeout rule"
            )

    def test_every_stage_names_its_harnesses(self) -> None:
        """A stage that does not name its models cannot rotate."""
        for path in stage_files():
            assert load_stage(path).harnesses, f"{path.name} declares no harness"

    def test_every_stage_writes_to_its_log(self) -> None:
        """The log path is a binding, so the stage must consume it."""
        for sid, step in load(PIPELINE).steps.items():
            assert "LOG_PATH" in step["bindings"], (
                f"step {sid} binds no log path for its stage to write"
            )

    def test_a_stage_never_declares_the_harness_token(self) -> None:
        """``{{harness}}`` is engine-provided; a stage that declares it is pinning
        a model the engine is about to rotate away from."""
        for path in stage_files():
            assert "harness" not in load_stage(path).placeholders


class TestWorkerDeclarations:
    """What each worker file declares about its own interface."""

    def worker_files(self) -> list[Path]:
        """Return every worker file the example's stages declare.

        Returns:
            The worker paths, resolved from each stage file's directory.
        """
        pipe = load(PIPELINE)
        found: list[Path] = []
        for sid in pipe.steps:
            stage_path = pipe.stage_path(sid)
            for rel in load_stage(stage_path).workers:
                found.append((stage_path.parent / rel).resolve())
        return found

    def test_at_least_one_worker_is_declared(self) -> None:
        """The worker contract is part of the format, so it must be shown."""
        assert self.worker_files(), "no stage declares a worker"

    def test_every_worker_declares_its_slots(self) -> None:
        """``## You own`` is the interface the parent fills; without it a worker
        invents its own scope.

        Source: workercheck.py, both headings "were added because a missing one had
        already cost a run".
        """
        for path in self.worker_files():
            text = path.read_text()
            for heading in REQUIRED_HEADINGS:
                assert heading in text, f"{path.name} lacks {heading!r}"

    def test_every_worker_declares_its_order(self) -> None:
        """Ownership comes first: the parent fills the slots from the front."""
        for path in self.worker_files():
            text = path.read_text()
            assert text.index(REQUIRED_HEADINGS[0]) < text.index(
                REQUIRED_HEADINGS[1]
            ), f"{path.name} reports back before it says what it owns"

    def test_the_worker_contract_check_passes(self) -> None:
        """The shipped example must satisfy the check the engine ships."""
        assert check_workers(PIPELINE)["ok"]


class TestTheDocsMatchTheCode:
    """A document that disagrees with the code is a finding, not a formality."""

    def test_the_worker_headings_the_check_requires_are_documented(self) -> None:
        """The docs and the check must name the same two headings."""
        docs = ROOT / "docs" / "worker-contract.md"
        if not docs.is_file():
            pytest.skip("docs/worker-contract.md is not written yet")
        text = docs.read_text()
        for heading in REQUIRED_HEADINGS:
            assert heading in text

    def test_the_lifecycle_points_are_documented(self) -> None:
        """A hook point nobody documented is a point nobody will use."""
        from glide.hooks import LIFECYCLE_POINTS

        docs = ROOT / "docs" / "hooks.md"
        if not docs.is_file():
            pytest.skip("docs/hooks.md is not written yet")
        text = docs.read_text()
        for point in LIFECYCLE_POINTS:
            assert f"`{point}`" in text, f"docs/hooks.md does not document {point}"

    def test_every_step_key_is_documented(self) -> None:
        """The pipeline format is only usable if every key is written down."""
        from glide.pipeline import STEP_KEYS

        docs = ROOT / "docs" / "pipeline-format.md"
        if not docs.is_file():
            pytest.skip("docs/pipeline-format.md is not written yet")
        text = docs.read_text()
        for key in sorted(STEP_KEYS):
            assert f"`{key}`" in text, f"docs/pipeline-format.md omits {key!r}"

    def test_every_stage_key_is_documented(self) -> None:
        """Same for the stage format."""
        from glide.stage import STAGE_KEYS

        docs = ROOT / "docs" / "stage-format.md"
        if not docs.is_file():
            pytest.skip("docs/stage-format.md is not written yet")
        text = docs.read_text()
        for key in sorted(STAGE_KEYS):
            assert f"`{key}`" in text, f"docs/stage-format.md omits {key!r}"

    def test_every_known_cli_is_documented(self) -> None:
        """An adapter the docs do not mention is one nobody will configure."""
        from glide.harness.registry import KNOWN_CLIS

        docs = ROOT / "docs" / "harnesses.md"
        if not docs.is_file():
            pytest.skip("docs/harnesses.md is not written yet")
        text = docs.read_text()
        for cli in sorted(KNOWN_CLIS):
            assert f"`{cli}`" in text, f"docs/harnesses.md omits {cli!r}"

    def test_the_documented_exit_codes_match_the_cli(self) -> None:
        """A documented exit code that is not the real one breaks every host."""
        from glide import cliparse as codes

        docs = ROOT / "docs" / "running.md"
        if not docs.is_file():
            pytest.skip("docs/running.md is not written yet")
        text = docs.read_text()
        for code in (
            codes.EXIT_OK,
            codes.EXIT_TERMINAL,
            codes.EXIT_CONFIG,
            codes.EXIT_INTERRUPTED,
        ):
            assert str(code) in text


class TestTheRevisionLoop:
    """The shipped revision loop reaches its bound instead of failing early."""

    def test_a_second_review_pass_routes_back_to_revise(self) -> None:
        """Routing from review back to revise on its second pass is not a cap hit."""
        run = SimpleNamespace(
            pipe=load(PIPELINE),
            rerun_step=None,
            visits={"draft": 1, "review": 2, "revise": 1},
        )
        assert loop_exhausted(run, "review", "revise") is False

    def test_the_loop_is_bounded_by_the_review_cap(self) -> None:
        """Review's own cap stops the loop once review has run its rounds."""
        run = SimpleNamespace(
            pipe=load(PIPELINE),
            rerun_step=None,
            visits={"draft": 1, "review": 4, "revise": 3},
        )
        assert loop_exhausted(run, "review", "revise") is True
