# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Resolving a step's bindings, and rendering its task file.

A binding value is one of five things: a format string over the run's context, the
output of another step, the *authoritative task snapshot* of another step, a join
of sources, or whatever step routed here. This module turns one into text.

The interesting case is ``{task: step}``. A completed step is read from the
snapshot the ledger names — the exact prompt the successful agent saw — and never
by re-rendering the current stage template. Re-rendering would inject a stage
file that has since been edited, and a model name from the current rotation slot
rather than the one that did the work. Both would present history as if it were
current, which is the failure the whole attempt-authority mechanism exists to
prevent.

Every read is fail-closed. If a referenced step has output but no usable ledger
entry, rendering stops rather than guessing from the first rotation slot: a
plausible-looking wrong context is worse than a clear error, because the agent
cannot tell it was fabricated.
"""

from __future__ import annotations

import subprocess
from typing import Any

from glide.authority import (
    ATTEMPT_AUTHORITY,
    strip_nonce_footer,
)
from glide.errors import Fail
from glide.jsonio import sha_str
from glide.stage import HARNESS_TOKEN, TOKEN_RE

# The default separator for a join. A blank line, because the parts are usually
# distinct documents and running them together reads as one.
DEFAULT_SEP = "\n\n"

# The sentinel that marks "no cycle set supplied yet", so the first call seeds the
# set with its own step rather than treating itself as a cycle.
_UNSEEN = ...


def resolve(
    run: Any, step_id: str, src: Any, ctx: dict[str, Any], seen: frozenset[str]
) -> str:
    """Resolve one binding source to text.

    Args:
        run: The run being rendered.
        step_id: The step the binding belongs to.
        src: The binding value, already validated.
        ctx: The step's rendering context.
        seen: The steps already being resolved, for cycle detection.

    Returns:
        The resolved text.

    Raises:
        Fail: A format string is malformed, a task reference cycles, or an
            authoritative snapshot is missing, tampered, or unprovable.
    """
    if isinstance(src, str):
        try:
            return str(src.format(**ctx))
        except (KeyError, ValueError, IndexError, TypeError, AttributeError) as err:
            raise Fail(
                f"step {step_id}: binding {src!r} formats badly ({err})"
            ) from err
    if "output" in src:
        return str(run.outputs.get(str(src["output"]), ""))
    if "prev_output" in src:
        return str(run.outputs.get(run.prev_step, "")) if run.prev_step else ""
    if "task" in src:
        return _task_text(run, step_id, src["task"], seen)
    parts = [resolve(run, step_id, item, ctx, seen) for item in src["join"]]
    return str(src.get("sep", DEFAULT_SEP)).join(parts)


def _task_text(run: Any, step_id: str, source_sid: str, seen: frozenset[str]) -> str:
    """Resolve a ``{task: step}`` reference from the authoritative snapshot.

    Args:
        run: The run being rendered.
        step_id: The step the reference belongs to.
        source_sid: The step whose task is wanted.
        seen: The steps already being resolved.

    Returns:
        The stored snapshot with its nonce footer stripped.

    Raises:
        Fail: The reference cycles, the snapshot is unprovable, or a completed
            step's record is missing, tampered, or outside the run directory.
    """
    if source_sid in seen:
        raise Fail(f"task reference cycle at step {source_sid}")
    attempt = run.prove_authority(source_sid) if run.require_authoritative else None
    if attempt is not None:
        return _snapshot_text(run, source_sid, attempt)
    if run.require_authoritative and source_sid in run.outputs:
        raise Fail(
            f"task reference {source_sid!r} has output but no valid ledger "
            "entry; refusing to guess its harness"
        )
    return render_task(
        run,
        source_sid,
        seen | {step_id},
        harness_name=run.display_name(source_sid, run.preview_harness(source_sid)),
        include_authority=False,
    )


def _snapshot_text(run: Any, source_sid: str, attempt: dict[str, Any]) -> str:
    """Read and verify the stored task snapshot a ledger entry names.

    Args:
        run: The run being rendered.
        source_sid: The step whose snapshot is wanted.
        attempt: Its validated ledger entry.

    Returns:
        The snapshot text, nonce footer removed.

    Raises:
        Fail: The snapshot has moved, escaped the run directory, or no longer
            matches its recorded hash.
    """
    from glide.jsonio import require_inside

    rel = attempt.get("task_file")
    if not isinstance(rel, str) or not rel:
        raise Fail(f"ledger entry for {source_sid!r} has no task file")
    path = require_inside(run.run_dir, rel, f"ledger.json task file for {source_sid!r}")
    try:
        content = path.read_text()
    except OSError as err:
        raise Fail(f"authoritative task for {source_sid!r} unreadable: {err}") from err
    expected = attempt.get("task_sha256")
    if isinstance(expected, str) and expected and sha_str(content) != expected:
        raise Fail(
            f"authoritative task for {source_sid!r} changed since completion; "
            "refusing to use a tampered snapshot"
        )
    # A stored nonce is valid only for its own invocation. Leaving it in would
    # let a downstream step echo it as a signal token.
    return strip_nonce_footer(content)


def render_task(
    run: Any,
    step_id: str,
    seen: frozenset[str] | Any = _UNSEEN,
    harness_name: str | None = None,
    include_authority: bool = True,
) -> str:
    """Render one step's task file.

    Args:
        run: The run being rendered.
        step_id: The step to render.
        seen: The steps already being resolved, for cycle detection.
        harness_name: The display name of the harness actually running, or
            ``None`` to use the step's planned one.
        include_authority: Prepend the attempt-authority notice. True when the
            rendered file is a live prompt; false when it is being inlined into
            another prompt, which gets the notice from its own header.

    Returns:
        The rendered prompt.

    Raises:
        Fail: A body token has no value, or a binding cannot be resolved.
    """
    if seen is _UNSEEN:
        seen = frozenset({step_id})
    elif step_id in seen:
        raise Fail(f"task reference cycle at step {step_id}")
    stage: Any = run.stages[step_id]
    step: dict[str, Any] = run.steps[step_id]
    context = dict(run.ctx(step_id), agent=step_id, round=run.visits.get(step_id, 1))
    values = {
        name: resolve(run, step_id, source, context, seen | {step_id})
        for name, source in step["bindings"].items()
    }
    # {{harness}} always resolves: the actual invocation name when given, else
    # this step's planned name. It is never a pipeline binding, so a prompt can
    # never pin a model the engine is about to rotate away from.
    values[HARNESS_TOKEN] = (
        harness_name
        if harness_name is not None
        else run.display_name(step_id, run.preview_harness(step_id))
    )

    def substitute(match: Any) -> str:
        token = match.group(1)
        if token not in values:
            raise Fail(f"step {step_id}: unbound body token {token!r}")
        return str(values[token])

    rendered = TOKEN_RE.sub(substitute, stage.body)
    return f"{ATTEMPT_AUTHORITY}\n\n{rendered}" if include_authority else rendered


def resume_frame(run: Any, step_id: str) -> str:
    """Build the preamble for a re-attempted step.

    Tells the agent its previous attempt was interrupted, shows the working-tree
    state so it does not redo finished work, and repeats the signal requirement.
    The previous attempt's instructions follow below it.

    Args:
        run: The run being resumed.
        step_id: The step about to re-run.

    Returns:
        The preamble text.
    """
    lines = [
        "## RESUMED ATTEMPT — read this first",
        "",
        "Your previous attempt at this step was interrupted. The full original",
        "instructions follow below. Do NOT redo work that is already done.",
        "Inspect the state described here first, then continue from where the",
        "previous attempt stopped. The previous task file is history unless",
        "`ledger.json` names it as the completed task; ignore model names in every",
        "other attempt file, because the ledger entry is authoritative.",
        "",
    ]
    lines += _tree_evidence(run.repo)
    required = run.steps[step_id].get("require_file")
    if required:
        path = run.run_dir / required
        if path.is_file() and path.stat().st_size > 0:
            lines.append(
                f"- Expected artifact {required}: PRESENT "
                f"({path.stat().st_size} bytes) — build on it."
            )
        else:
            lines.append(
                f"- Expected artifact {required}: MISSING — it was never "
                "written; produce it."
            )
    lines += [
        "- Your previous reply for this step was lost; only the file state above "
        "is trustworthy.",
        "- Finish with the same final-line signal the original instructions demand.",
        "",
    ]
    return "\n".join(lines)


def _tree_evidence(repo: Any) -> list[str]:
    """Summarise the working tree, best-effort.

    Args:
        repo: The working directory.

    Returns:
        Lines describing tracked-file changes, or a note that they are
        unavailable. Evidence is best-effort: a repository that does not answer
        must not stop a resume.
    """
    from glide.headpin import GIT_TIMEOUT_S

    lines: list[str] = []
    try:
        status = subprocess.run(
            ["git", "status", "--porcelain=v1", "--untracked-files=no"],
            cwd=str(repo),
            capture_output=True,
            text=True,
            timeout=GIT_TIMEOUT_S,
            check=False,
        )
        touched = [line for line in status.stdout.splitlines() if line.strip()][:20]
    except Exception:  # noqa: BLE001 - evidence is best-effort
        touched = None
    if touched is None:
        lines.append("- Working tree state: unavailable (git did not respond).")
    elif not touched:
        lines.append("- Working tree (tracked files): clean, no partial edits visible.")
    else:
        lines.append(
            f"- Working tree: {len(touched)} tracked file(s) touched "
            "(showing up to 20):"
        )
        lines += [f"  {line}" for line in touched]
    return lines


__all__ = [
    "DEFAULT_SEP",
    "render_task",
    "resolve",
    "resume_frame",
]
