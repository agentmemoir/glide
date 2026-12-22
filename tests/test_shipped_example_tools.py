# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The shipped example starts with the tools the README pictures.

Each stage lists its harnesses in rotation order, and a first run takes the head
of the list. The stage files are read directly, so no local overlay, saved plan,
or installed CLI can change the answer.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from glide.harness.launch import build_launch, resolve_harness
from glide.pipeline import load
from glide.stage import load_stage

PIPELINE = Path(__file__).resolve().parents[1] / "examples" / "pipeline.yaml"

CLAUDE = [
    *("claude", "--dangerously-skip-permissions"),
    *("--model", "sonnet", "--effort", "high", "POINTER"),
]
CODEX = [
    *("codex", "--dangerously-bypass-approvals-and-sandbox"),
    *("-c", "model_provider=openai", "-m", "gpt-5.6-terra"),
    *("-c", "model_reasoning_effort=high", "POINTER"),
]
CURSOR = ["agent", "POINTER"]


@pytest.mark.parametrize(
    ("step", "harness", "name", "command"),
    [
        ("draft", "claude:sonnet@high", "Claude Code", CLAUDE),
        ("review", "codex:openai/gpt-5.6-terra@high", "Codex", CODEX),
        ("revise", "cursor:auto", "Cursor", CURSOR),
        ("finalize", "claude:sonnet@high", "Claude Code", CLAUDE),
    ],
)
def test_a_step_starts_with_the_pictured_tool(
    step: str, harness: str, name: str, command: list[str]
) -> None:
    """The head of each list is the pictured id, name, and launch command."""
    stage = load_stage(load(PIPELINE).stage_path(step))
    head = stage.harnesses[0]
    assert (head, stage.display_name(head)) == (harness, name)
    assert build_launch(resolve_harness(head), "POINTER").cmd == command
