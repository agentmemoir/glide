# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The static worker-contract check.

Stage files stay lean orchestrators; the execution detail for a spawned worker
lives in a worker file that the engine never loads. Nothing validates that
contract at run time, so this is the static catch: every worker a stage declares
must exist, and must carry the two headings that make a worker spawnable.

The contract, and why each half exists:

* **``## You own``** names the slots the parent fills per spawn. A worker without
  it has no declared interface, so the parent has nothing to fill and the worker
  invents its own scope.
* **``## Report back``** names what the worker returns. A worker without it has no
  declared output, so the parent has to guess how to read the result.

**Workers are declared, not discovered.** A stage lists its workers in its
frontmatter, and each path resolves relative to the *stage file's* directory —
the same rule the engine uses for stage paths. Nothing here knows or assumes a
directory name, and no worker is found by grepping a tree for a filename pattern.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from glide.examine import is_file
from glide.stage import load_stage

# The headings a worker file must declare, in the order they must appear. Both were
# added because a missing one had already cost a run.
REQUIRED_HEADINGS = ("## You own", "## Report back")

# Note on what is *not* checked here. "A worker must never signal, and must never
# spawn another worker" is a real rule, but a substring search for those phrases
# fires on the very sentence that forbids them — the check cannot tell a
# prohibition from an instruction, so it would fail every correctly-written
# worker. A negative textual assertion is only sound when the forbidden wording
# and the prohibiting wording cannot collide, and here they are the same words.
#
# What is checked instead is the ordering: a worker that declares what it reports
# back *before* declaring what it owns is malformed, because the parent fills the
# ownership slots from the front of the file. That is mechanical, it has no false
# positives, and it is a real failure mode.


def check_workers(pipeline_path: Path) -> dict[str, Any]:
    """Check every worker a pipeline's stages declare.

    Args:
        pipeline_path: The pipeline file. Its directory is what stage paths resolve
            against, and each stage's own directory is what worker paths resolve
            against.

    Returns:
        A report naming each worker, whether it is present, and which headings it
        is missing. ``ok`` is the pass/fail signal.
    """
    from glide.errors import Fail
    from glide.pipeline import load as load_pipeline

    try:
        pipe = load_pipeline(Path(pipeline_path))
    except Fail as err:
        return {"ok": False, "errors": [str(err)], "workers": []}

    workers: dict[str, dict[str, Any]] = {}
    for step_id, stage in pipe.stages.items():
        stage_dir = pipe.stage_path(step_id).parent
        for rel in stage.workers:
            problems: list[str] = []
            path = (stage_dir / rel).resolve()
            try:
                if is_file(path, f"worker {rel}"):
                    problems += _check_file(path, rel)
                else:
                    problems.append(
                        f"step {step_id} declares worker {rel!r}, which does not "
                        f"exist (resolved to {path})"
                    )
            except Fail as err:
                problems.append(str(err))
            workers[f"{step_id} -> {rel}"] = {
                "path": rel,
                "step": step_id,
                "errors": problems,
            }

    errors = [problem for item in workers.values() for problem in item["errors"]]
    if not workers:
        errors.append(
            "no workers declared by any stage; a stage that spawns workers must "
            "list them in its frontmatter"
        )
    return {
        "ok": not errors,
        "pipeline": str(pipeline_path),
        "workers": [
            {"step": item["step"], "path": item["path"], "ok": not item["errors"]}
            for item in workers.values()
        ],
        "errors": errors,
    }


def _check_file(path: Path, rel: str) -> list[str]:
    """Check one worker file's headings and their order.

    Args:
        path: The worker file.
        rel: Its declared path, for error messages.

    Returns:
        The problems found, empty when the worker satisfies the contract.
    """
    try:
        text = path.read_text()
    except (OSError, UnicodeDecodeError) as err:
        return [f"worker {rel} cannot be read ({err})"]
    problems: list[str] = []
    positions: list[int] = []
    for heading in REQUIRED_HEADINGS:
        index = text.find(heading)
        if index < 0:
            problems.append(f"worker {rel} lacks the slot heading {heading!r}")
        positions.append(index)
    if all(index >= 0 for index in positions) and positions[0] > positions[1]:
        problems.append(
            f"worker {rel} declares {REQUIRED_HEADINGS[1]!r} before "
            f"{REQUIRED_HEADINGS[0]!r}; the parent fills the ownership slots from "
            "the front of the file"
        )
    return problems


def stage_worker_paths(stage_path: Path) -> tuple[str, ...]:
    """Return the workers one stage file declares.

    Args:
        stage_path: The stage file.

    Returns:
        The declared worker paths, relative to the stage file's directory.
    """
    return load_stage(stage_path).workers


__all__ = [
    "REQUIRED_HEADINGS",
    "check_workers",
    "stage_worker_paths",
]
