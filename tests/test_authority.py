# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Tests for attempt authority, the ledger, and the crash journal.

Source: ``glide/authority.py``, ``glide/migration.py``, ``glide/ledger.py``, and
``glide/commit.py``.

These modules all exist to answer one question: *which attempt actually
completed this step?* Every rule here is fail-closed, because the failure they
prevent is invisible. A wrong answer does not crash — it hands a later step a
stale model name and a superseded instruction list, both presented as current.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from builders import HARNESS_A
from glide.authority import (
    ATTEMPT_AUTHORITY,
    NONCE_FOOTER,
    authoritative_attempt,
    load_ledger,
    output_matches,
    strip_nonce_footer,
    task_files,
)
from glide.errors import Fail
from glide.jsonio import sha_str
from glide.ledger import artifact_is_empty
from glide.pipeline import load
from glide.plan import plan_harnesses
from glide.run import Run
from glide.signals import find_console_signal


def build_run(
    build: Any,
    steps: dict[str, Any],
    root: Path,
    key: str = "rk",
    **kwargs: Any,
) -> Run:
    """Load a pipeline and return a run over it, with its plan decided.

    Args:
        build: The pipeline-builder fixture.
        steps: Step id to its definition.
        root: The working directory for the run.
        key: The rotation key.
        **kwargs: Forwarded to the pipeline builder, for ``ends`` and the like.

    Returns:
        The run, with a plan built from a stubbed PATH.
    """
    path = build(steps, **kwargs)
    pipe = load(path)
    run_dir = root / "rd"
    run_dir.mkdir(exist_ok=True)
    run = Run(pipe, root, {"run_number": 1}, run_dir, root, key)
    plan, _changed = plan_harnesses(run, lookup=lambda name: f"/stub/{name}")
    run.plan = plan
    return run


class TestNonceFooter:
    """A stored nonce must never look like a live signal token."""

    def test_the_footer_is_stripped(self) -> None:
        """A downstream step that inherited the token could echo it.

        Source: authority.py, "A stored nonce is valid only for its own invocation.
        Leaving it in would let a downstream step echo it as a signal token."
        """
        text = "Do the work.\n\n## Signal nonce for this invocation: `ab12`\n\nmore"
        assert strip_nonce_footer(text) == "Do the work.\n"

    def test_text_without_a_footer_is_unchanged(self) -> None:
        """A prompt written before nonces existed must still read correctly."""
        assert strip_nonce_footer("Do the work.\n") == "Do the work.\n"

    def test_only_the_final_footer_is_cut(self) -> None:
        """Cutting at the marker, not at the end, keeps trailing text."""
        text = "A\n\n## Signal nonce for this invocation: `x`\n\nB"
        assert "B" not in strip_nonce_footer(text)

    def test_the_footer_does_not_close_a_step_from_the_console(self) -> None:
        """The live nonce must not sit near a done-shaped word.

        The footer is read in the console, so a live nonce beside ``STAGE_DONE``
        or ``REVIEW_DONE`` would let the console scan close the step. The
        examples use a placeholder, and this holds even with the code-span
        backticks stripped, as a renderer would remove them.
        """
        nonce = "3866ce43"
        footer = NONCE_FOOTER.format(nonce=nonce)
        for capture in (footer, footer.replace("`", "")):
            for when in (["STAGE_DONE"], ["REVIEW_DONE"], None):
                assert find_console_signal(capture, when, nonce) is None

    def test_the_authority_notice_names_the_ledger(self) -> None:
        """The notice is the only thing telling a reader which file to believe.

        Source: authority.py, the notice exists because "every other task file is
        an incomplete or superseded attempt".
        """
        assert "ledger.json" in ATTEMPT_AUTHORITY
        assert "superseded" in ATTEMPT_AUTHORITY

    def test_the_notice_dismisses_model_differences(self) -> None:
        """A model-name difference is history, never a finding."""
        flat = " ".join(ATTEMPT_AUTHORITY.split())
        assert "never a finding" in flat


class TestTaskFileNaming:
    """A task file's name is what the ledger points at, so it is checked."""

    def test_attempts_are_listed_oldest_first(self, tmp_path: Path) -> None:
        """Ordering is load-bearing: migration picks by visit number."""
        for visit in (1, 2, 10):
            (tmp_path / f"s-task-r{visit}.md").write_text("x")
        assert task_files(tmp_path, "s") == [
            "s-task-r1.md",
            "s-task-r2.md",
            "s-task-r10.md",
        ]

    def test_resume_prompts_are_excluded(self, tmp_path: Path) -> None:
        """A resume prompt is not an attempt, and naming it would be wrong."""
        (tmp_path / "s-task-r1.md").write_text("x")
        (tmp_path / "s-resume-r1.md").write_text("x")
        assert task_files(tmp_path, "s") == ["s-task-r1.md"]

    def test_other_steps_are_excluded(self, tmp_path: Path) -> None:
        """A step's snapshot must not be mistaken for its own attempt."""
        (tmp_path / "s-task-r1.md").write_text("x")
        (tmp_path / "t-task-r1.md").write_text("x")
        assert task_files(tmp_path, "s") == ["s-task-r1.md"]


class TestLedgerShape:
    """A malformed ledger is a halt, never a fallback to a planned model."""

    def test_absent_ledger_is_none(self, tmp_path: Path) -> None:
        """A run with no completions yet has no ledger."""
        assert load_ledger(tmp_path) is None

    def test_unparseable_ledger_stops_the_run(self, tmp_path: Path) -> None:
        """Silently treating it as empty would drop real completion records."""
        (tmp_path / "ledger.json").write_text("{not json")
        with pytest.raises(Fail, match="does not parse"):
            load_ledger(tmp_path)

    @pytest.mark.parametrize(
        "body", ['{"order": []}', '{"steps": {}}', '{"order": {}, "steps": {}}', "[]"]
    )
    def test_misshapen_ledger_stops_the_run(self, tmp_path: Path, body: str) -> None:
        """Each of these cannot answer "which attempt completed", so it is refused."""
        (tmp_path / "ledger.json").write_text(body)
        with pytest.raises(Fail, match="invalid shape|not a mapping"):
            load_ledger(tmp_path)


class TestAuthoritativeAttempt:
    """Every read of a completion record is fail-closed."""

    def test_no_entry_returns_none(self, tmp_path: Path) -> None:
        """A step with no completion has no attempt."""
        (tmp_path / "ledger.json").write_text('{"order": [], "steps": {}}')
        assert authoritative_attempt(tmp_path, "s", lambda h: h) is None

    def test_a_pre_authority_entry_is_refused_by_name(self, tmp_path: Path) -> None:
        """The read path never migrates; it names the command that does.

        Source: authority.py, "This function is strictly read-only: it never
        migrates and never writes." A dry-run preview and a live resume share this
        code, so it must not mutate run state.
        """
        (tmp_path / "ledger.json").write_text(
            json.dumps({"order": ["s"], "steps": {"s": {"harness": HARNESS_A}}})
        )
        with pytest.raises(Fail, match="--migrate-ledger"):
            authoritative_attempt(tmp_path, "s", lambda h: h)

    def test_a_tampered_snapshot_is_refused(self, tmp_path: Path) -> None:
        """The hash is the proof; changing the file changes the proof.

        Source: authority.py, "Every read here is **fail-closed**. A missing,
        malformed, tampered, or out-of-tree ledger entry raises rather than falling
        back to the stage template."
        """
        task = tmp_path / "s-task-r1.md"
        task.write_text("the real prompt")
        (tmp_path / "ledger.json").write_text(
            json.dumps(
                {
                    "order": ["s"],
                    "steps": {
                        "s": {
                            "signal": "S_DONE",
                            "harness": HARNESS_A,
                            "authoritative": True,
                            "task_file": "s-task-r1.md",
                            "task_sha256": sha_str("something else"),
                        }
                    },
                }
            )
        )
        with pytest.raises(Fail, match="changed since completion"):
            authoritative_attempt(tmp_path, "s", lambda h: h)

    def test_a_snapshot_outside_the_run_directory_is_refused(
        self, tmp_path: Path
    ) -> None:
        """Containment is checked after resolution, so a symlink cannot escape.

        Source: jsonio.py, "Resolution happens *before* the containment test, so a
        symlink pointing out of the run directory is caught rather than followed."
        """
        outside = tmp_path.parent / "outside.md"
        outside.write_text("elsewhere")
        (tmp_path / "ledger.json").write_text(
            json.dumps(
                {
                    "order": ["s"],
                    "steps": {
                        "s": {
                            "signal": "S_DONE",
                            "harness": HARNESS_A,
                            "authoritative": True,
                            "task_file": "../outside.md",
                            "task_sha256": sha_str("elsewhere"),
                        }
                    },
                }
            )
        )
        with pytest.raises(Fail, match="escapes the run directory"):
            authoritative_attempt(tmp_path, "s", lambda h: h)

    def test_a_task_file_with_the_wrong_name_is_refused(self, tmp_path: Path) -> None:
        """The name shape is checked so a resume prompt cannot be named instead."""
        (tmp_path / "notes.md").write_text("x")
        (tmp_path / "ledger.json").write_text(
            json.dumps(
                {
                    "order": ["s"],
                    "steps": {
                        "s": {
                            "signal": "S_DONE",
                            "harness": HARNESS_A,
                            "authoritative": True,
                            "task_file": "notes.md",
                            "task_sha256": sha_str("x"),
                        }
                    },
                }
            )
        )
        with pytest.raises(Fail, match="wrong name"):
            authoritative_attempt(tmp_path, "s", lambda h: h)

    def test_attribution_must_agree_with_the_harness(self, tmp_path: Path) -> None:
        """A record that names one model in each of two fields is not trustworthy."""
        (tmp_path / "s-task-r1.md").write_text("x")
        (tmp_path / "ledger.json").write_text(
            json.dumps(
                {
                    "order": ["s"],
                    "steps": {
                        "s": {
                            "signal": "S_DONE",
                            "harness": HARNESS_A,
                            "agent": "Some Other Model",
                            "authoritative": True,
                            "task_file": "s-task-r1.md",
                            "task_sha256": sha_str("x"),
                        }
                    },
                }
            )
        )
        with pytest.raises(Fail, match="harness and agent disagree"):
            authoritative_attempt(tmp_path, "s", lambda h: h)


class TestOutputMatching:
    """Whether a ledger entry still proves completion."""

    def test_matching_output_is_proven(self) -> None:
        """The normal recovery check."""
        assert output_matches({"output_sha256": sha_str("out")}, "out")

    def test_changed_output_is_not_proven(self) -> None:
        """A different output means the work changed after completion."""
        assert not output_matches({"output_sha256": sha_str("out")}, "other")

    def test_a_missing_hash_is_not_proof(self) -> None:
        """Absence of evidence is not evidence of completion."""
        assert not output_matches({}, "out")
        assert not output_matches({"output_sha256": ""}, "out")


class TestArtifacts:
    """The artifact gate, and what counts as "nothing to do"."""

    def test_empty_findings_report_is_empty(self, tmp_path: Path) -> None:
        """Both lists empty means the reviewer found nothing.

        Source: ledger.py, "A findings-style report is actionable when either
        defect findings or directly in-scope issue candidates remain."
        """
        path = tmp_path / "f.json"
        path.write_text(json.dumps({"findings": [], "addressed_issues": []}))
        assert artifact_is_empty(path)

    def test_issue_only_report_is_actionable(self, tmp_path: Path) -> None:
        """A report that closed issues is not an empty report."""
        path = tmp_path / "f.json"
        path.write_text(json.dumps({"findings": [], "addressed_issues": [{"n": 1}]}))
        assert not artifact_is_empty(path)

    def test_finding_report_is_actionable(self, tmp_path: Path) -> None:
        """The obvious case."""
        path = tmp_path / "f.json"
        path.write_text(json.dumps({"findings": [{"id": "F-1"}]}))
        assert not artifact_is_empty(path)

    def test_plain_text_uses_the_non_empty_rule(self, tmp_path: Path) -> None:
        """A non-findings artifact keeps the original behaviour."""
        path = tmp_path / "notes.md"
        path.write_text("something")
        assert not artifact_is_empty(path)

    def test_whitespace_only_text_is_empty(self, tmp_path: Path) -> None:
        """A file of newlines is no more actionable than an empty one."""
        path = tmp_path / "notes.md"
        path.write_text("   \n\n")
        assert artifact_is_empty(path)

    def test_unreadable_artifact_stops_the_run(self, tmp_path: Path) -> None:
        """An artifact that cannot be read is not an empty artifact."""
        with pytest.raises(Fail, match="unreadable"):
            artifact_is_empty(tmp_path / "absent.json")
