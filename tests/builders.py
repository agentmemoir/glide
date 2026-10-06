# Copyright 2026 Agent Memoir Developers (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Fixture builders: pipelines, stages, stub binaries, and stub harnesses.

Split out of ``conftest.py`` so the fixtures and the text they generate can
be read, and changed, independently. A test imports these by name; ``conftest``
re-exports the ones most tests want.
"""

from __future__ import annotations

import json
import stat
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any, cast

# The two harness ids the fixtures use. Availability is decided by the fake PATH,
# never by what is really installed, so these only need distinct binaries.
HARNESS_A = "opencode:alpha/model-one@high"
HARNESS_B = "agy:beta/model-two"
HARNESS_C = "cmd:gamma/model-three@max"

# The display name each fixture harness id renders to.
NAMES = {HARNESS_A: "Alpha One", HARNESS_B: "Beta Two", HARNESS_C: "Gamma Three"}

# The binaries those ids need. `agy` and `cmd` map to their own names; `opencode`
# likewise, so a stub directory can satisfy exactly the ids a test wants.
BINARIES = {HARNESS_A: "opencode", HARNESS_B: "agy", HARNESS_C: "cmd"}


def stage_text(
    name: str = "fixture",
    harnesses: Iterable[str] = (HARNESS_A,),
    placeholders: Iterable[str] = ("X",),
    body: str = "Do {{X}} on {{harness}}.",
    *,
    description: str = "A fixture stage.",
    workers: Iterable[str] = (),
) -> str:
    """Build one stage file's text.

    Args:
        name: The stage's agent name.
        harnesses: The harness ids the stage rotates through.
        placeholders: The placeholder names the stage declares.
        body: The prompt, using ``{{NAME}}`` tokens.
        description: The stage's one-line description.
        workers: Worker paths to declare, relative to the stage file.

    Returns:
        The stage file text.
    """
    ids = list(harnesses)
    names = "".join(f"  '{h}': {NAMES.get(h, h)!r}\n" for h in ids)
    declared = "".join(f"  {token}: a placeholder\n" for token in placeholders)
    worker_lines = "".join(f"  - {path}\n" for path in workers)
    workers_block = f"workers:\n{worker_lines}" if worker_lines else ""
    return (
        "---\n"
        f"name: {name}\n"
        f"description: {description}\n"
        f"harness: {ids!r}\n"
        f"harness_names:\n{names}"
        f"{workers_block}"
        f"placeholders:\n{declared}"
        "---\n"
        f"{body}\n"
    )


def write_stage(directory: Path, filename: str, **kwargs: Any) -> Path:
    """Write one stage file into a directory.

    Args:
        directory: Where to write it.
        filename: The stage file's name.
        **kwargs: Forwarded to :func:`stage_text`.

    Returns:
        The written path.
    """
    path = directory / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(stage_text(**kwargs))
    return path


def pipeline_yaml(
    steps: dict[str, Any],
    *,
    start: str = "",
    ends: Iterable[str] = ("completed",),
    run_dir: str = "run",
    inputs: dict[str, Any] | None = None,
    extra: str = "",
) -> str:
    """Build a pipeline file's text from a step mapping.

    Args:
        steps: Step id to its definition, rendered as YAML.
        start: The start step; defaults to the first step.
        ends: The terminal state names.
        run_dir: The run-directory template.
        inputs: The inputs block; defaults to the fixture's own.
        extra: Extra top-level YAML appended verbatim.

    Returns:
        The pipeline file text.
    """
    body = "\n".join(f"  {sid}:\n{_step_yaml(step)}" for sid, step in steps.items())
    head = start or next(iter(steps))
    declared = inputs or {"run_number": {"type": "int", "required": True}}
    return (
        "version: 1\n"
        f"run_dir: {run_dir!r}\n"
        "inputs:\n"
        + "".join(f"  {key}: {_input_yaml(value)}\n" for key, value in declared.items())
        + f"start: {head}\n"
        f"ends: {list(ends)!r}\n"
        f"{extra}"
        "steps:\n"
        f"{body}\n"
    )


def _step_yaml(step: dict[str, Any]) -> str:
    """Render one step definition as YAML.

    Args:
        step: The step definition.

    Returns:
        The YAML lines, indented for placement under a step id.
    """
    lines: list[str] = []
    for key, value in step.items():
        if key == "bindings":
            lines.append("    bindings:")
            for name, src in value.items():
                lines.append(f"      {name}: {_source_yaml(src)}")
        elif key == "when":
            lines.append("    when:")
            for sig, target in value.items():
                lines.append(f"      {sig!r}: {target}")
        elif key == "snapshot" and isinstance(value, dict):
            # Rendered key by key, so a deliberately half-specified snapshot still
            # produces parseable YAML and the engine gets to reject it on its own
            # rule rather than on a fixture artefact.
            lines.append("    snapshot:")
            for sub_key, sub_value in cast("dict[str, Any]", value).items():
                lines.append(f"      {sub_key}: {sub_value!r}")
        else:
            lines.append(f"    {key}: {value!r}")
    return "\n".join(lines)


def _source_yaml(src: Any) -> str:
    """Render one binding source as YAML.

    Args:
        src: A string, or a source mapping of any shape — including a
            deliberately malformed one.

    Returns:
        The YAML text. A mapping becomes a flow mapping, which keeps nested lists
        and booleans intact without a bespoke renderer per shape.
    """
    if isinstance(src, str):
        return repr(src)
    parts: list[str] = []
    for key, value in cast("dict[str, Any]", src).items():
        if isinstance(value, list):
            inner = ", ".join(
                _source_yaml(item) for item in cast("list[object]", value)
            )
            rendered = f"[{inner}]"
        elif isinstance(value, str):
            rendered = repr(value)
        else:
            rendered = str(value).lower() if isinstance(value, bool) else str(value)
        parts.append(f"{key}: {rendered}")
    return "{" + ", ".join(parts) + "}"


def _input_yaml(spec: Any) -> str:
    """Render one input spec as YAML.

    Args:
        spec: A bare default, or a spec mapping.

    Returns:
        The YAML text.
    """
    if not isinstance(spec, dict):
        return repr(spec)
    parts = ", ".join(
        f"{key}: {value!r}" for key, value in cast("dict[str, Any]", spec).items()
    )
    return "{" + parts + "}"


def make_stub_bin(directory: Path, names: Iterable[str]) -> Path:
    """Create stub executables in a directory, for use as a fake PATH.

    Args:
        directory: The directory to fill.
        names: The executable names to create.

    Returns:
        The directory.
    """
    directory.mkdir(parents=True, exist_ok=True)
    for name in names:
        stub = directory / name
        stub.write_text("#!/bin/sh\nexit 0\n")
        stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
    return directory


def stub_invoke(
    responses: dict[str, str] | None = None,
    *,
    fail_steps: Iterable[str] = (),
    missing_signal_steps: Iterable[str] = (),
) -> Any:
    """Build a stub harness that signals deterministically.

    The stub writes a real run log, because that is the channel the router reads.
    A stub that only returned a value would exercise a different code path than
    production uses.

    Args:
        responses: Step id to the signal token it emits, overriding the default.
        fail_steps: Steps whose first attempt produces no signal at all.
        missing_signal_steps: Steps that always produce no signal.

    Returns:
        A callable matching the router's ``invoke`` signature.
    """
    default = responses or {}
    fail = set(fail_steps)
    never = set(missing_signal_steps)
    seen: dict[str, int] = {}

    def invoke(
        harness: str,
        task_path: Path,
        log_path: Path,
        *,
        nonce: str | None = None,
        sid: str | None = None,
        **_: Any,
    ) -> tuple[str, dict[str, Any]]:
        step = str(sid or "step")
        seen[step] = seen.get(step, 0) + 1
        prefix = f"ran {harness} for {step}\n"
        token = default.get(step, f"{step.upper()}_DONE")
        if step in never or (step in fail and seen[step] == 1):
            log_path.write_text(prefix + "worked, but never signalled\n")
            return log_path.read_text(), {}
        line = f"{token} {nonce}" if nonce else token
        log_path.write_text(prefix + line + "\n")
        return log_path.read_text(), {}

    return invoke


def read_json(path: Path) -> Any:
    """Read a JSON file a test wrote or the engine wrote.

    Args:
        path: The file.

    Returns:
        The decoded value.
    """
    return json.loads(Path(path).read_text())


def ledger_of(run_dir: Path) -> dict[str, Any]:
    """Read a run's ledger.

    Args:
        run_dir: The run directory.

    Returns:
        The decoded ledger.
    """
    return read_json(run_dir / "ledger.json")


def resume_of(run_dir: Path) -> dict[str, Any]:
    """Read a run's resume state.

    Args:
        run_dir: The run directory.

    Returns:
        The decoded resume snapshot.
    """
    return read_json(run_dir / "resume.json")


__all__ = [
    "BINARIES",
    "HARNESS_A",
    "HARNESS_B",
    "HARNESS_C",
    "NAMES",
    "ledger_of",
    "make_stub_bin",
    "pipeline_yaml",
    "read_json",
    "resume_of",
    "stage_text",
    "stub_invoke",
    "write_stage",
]


# The type of a test's pipeline-builder fixture.
Builder = Callable[..., Path]
