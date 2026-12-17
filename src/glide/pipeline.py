# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The pipeline-file format, and its strict validation.

A pipeline file is the whole workflow: the run directory, the inputs, the
starting step, the terminal states, and the steps. Each step names a stage file
by path, binds that stage's placeholders, and declares its routing.

**Stage paths resolve relative to the pipeline file's own directory.** That one
rule is what lets the engine require no layout at all: a pipeline may live
anywhere, and its stages may live anywhere relative to it. Nothing in the engine
knows or assumes a directory name — not ``pipelines/``, not ``stages/``, not
``workers/``, not the ones in the bundled example.

Validation is strict on purpose. An unknown key, an edge that resolves nowhere,
a placeholder nobody bound, a body token nobody declared: each is a mistake that
would otherwise reach a coding agent as literal text and waste a whole step
before anyone noticed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from glide.errors import Fail
from glide.inputs import InputSpec, check_default_rounds, validate_inputs
from glide.jsonio import maybe_record, require_mapping, require_names
from glide.stage import Stage, load_stage
from glide.stepcheck import (
    check_bindings,
    check_source,
    check_step_id,
    check_target,
)

# Pipeline format version this engine handles.
PIPELINE_VERSION = 1

# Top-level keys a pipeline may declare.
TOP_KEYS = frozenset(
    {
        "version",
        "description",
        "run_dir",
        "state_dir",
        "run_id",
        "default_rounds",
        "inputs",
        "hooks",
        "start",
        "ends",
        "steps",
    }
)

# Per-step keys. Everything beyond the required three is optional.
STEP_KEYS = frozenset(
    {
        "stage",
        "record_as",
        "bindings",
        "when",
        "end",
        "require_file",
        "skip_when_empty",
        "snapshot",
        "max_rounds",
        "on_exhausted",
    }
)

# Top-level keys without which a pipeline cannot run.
_REQUIRED_TOP = ("run_dir", "inputs", "start", "ends", "steps")

# Per-step keys without which a step cannot run.
_REQUIRED_STEP = ("stage", "record_as", "bindings")


@dataclass(frozen=True, slots=True)
class Pipeline:
    """One validated pipeline.

    Attributes:
        version: The format version; always :data:`PIPELINE_VERSION`.
        run_dir: Format template for the run directory, over the inputs.
        steps: Step id to step definition.
        start: The step the run begins at.
        ends: The terminal state names.
        inputs: Input name to its spec.
        state_dir: Where cross-run engine state lives, or ``None`` to use the run
            directory's parent.
        run_id: Format template for the run's identifier, or ``None``.
        default_rounds: Round cap for steps that declare no ``max_rounds``.
        hooks: The declared lifecycle hooks.
        stages: Step id to its parsed stage file.
        path: The pipeline file itself.
        dir: The pipeline file's directory, which stage paths resolve against.
    """

    version: int
    run_dir: str
    steps: dict[str, dict[str, Any]]
    start: str
    ends: list[str]
    inputs: dict[str, InputSpec]
    state_dir: str | None = None
    run_id: str | None = None
    default_rounds: int = 1
    hooks: dict[str, Any] = field(default_factory=lambda: {})
    stages: dict[str, Stage] = field(default_factory=lambda: {})
    path: Path | None = None
    dir: Path | None = None

    def format_run_dir(self, inputs: dict[str, Any]) -> str:
        """Format the run directory template over the resolved inputs.

        Args:
            inputs: The resolved input values.

        Returns:
            The run directory, relative to the repository.

        Raises:
            Fail: The template names a missing input or is malformed.
        """
        try:
            return self.run_dir.format(**inputs)
        except (KeyError, IndexError, ValueError, TypeError, AttributeError) as err:
            raise Fail(
                f"run_dir template {self.run_dir!r} formats badly ({err})"
            ) from err

    def stage_path(self, step_id: str) -> Path:
        """Resolve a step's stage file relative to the pipeline's directory.

        Args:
            step_id: The step to resolve for.

        Returns:
            The resolved absolute stage path.

        Raises:
            Fail: The step is unknown.
        """
        if step_id not in self.steps:
            raise Fail(f"unknown step {step_id!r}")
        base = self.dir or Path.cwd()
        return (base / str(self.steps[step_id]["stage"])).resolve()

    def rounds_for(self, step_id: str) -> int:
        """Return the round cap that applies to a step.

        Args:
            step_id: The step to report for.

        Returns:
            The step's own ``max_rounds``, else the pipeline's default.

        Raises:
            Fail: The step is unknown.
        """
        if step_id not in self.steps:
            raise Fail(f"unknown step {step_id!r}")
        return int(self.steps[step_id].get("max_rounds", self.default_rounds))


def load(path: Path) -> Pipeline:
    """Load, validate, and resolve a pipeline file and its stages.

    Args:
        path: The pipeline YAML file.

    Returns:
        The validated pipeline, with every step's stage file parsed and the
        pipeline's own path recorded, so the run's plan can say which workflow it
        was decided for.

    Raises:
        Fail: The file cannot be read, the YAML does not parse, or the pipeline
            violates the format.
    """
    path = Path(path).resolve()
    try:
        text = path.read_text()
    except (OSError, UnicodeDecodeError) as err:
        raise Fail(f"pipeline: cannot read {path} ({err})") from err
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as err:
        raise Fail(f"pipeline YAML does not parse ({err})") from err
    return validate(raw, path.parent, path=path)


def validate(pipe: Any, pipe_dir: Path, path: Path | None = None) -> Pipeline:
    """Validate a decoded pipeline against the format.

    Args:
        pipe: The decoded YAML mapping.
        pipe_dir: The directory stage paths resolve against, normally the
            pipeline file's own parent.
        path: The pipeline file, when it was read from one.

    Returns:
        The validated pipeline, with every step's stage file parsed.

    Raises:
        Fail: Any rule of the format is violated. The message names the step and
            the key, so the fix is obvious from the error alone.
    """
    mapping = require_mapping(pipe, "pipeline")
    if mapping.get("version") != PIPELINE_VERSION:
        raise Fail(
            f"unsupported pipeline version {mapping.get('version')!r} "
            f"(this engine handles {PIPELINE_VERSION})"
        )
    for key in mapping:
        if key not in TOP_KEYS:
            raise Fail(f"unknown pipeline key {key!r}")
    for key in _REQUIRED_TOP:
        if key not in mapping:
            raise Fail(f"pipeline missing {key!r}")

    steps = require_mapping(
        mapping["steps"], "pipeline steps", "pipeline steps must be a mapping"
    )
    ends = require_names(
        mapping["ends"], "pipeline ends", "pipeline ends must be a list of state names"
    )
    if not isinstance(mapping["start"], str) or mapping["start"] not in steps:
        raise Fail(f"start {mapping['start']!r} resolves to no step")
    for end in ends:
        if end in steps:
            raise Fail(f"end state {end!r} collides with a step id")

    for sid in steps:
        check_step_id(sid)
    stages: dict[str, Stage] = {}
    for sid, step in steps.items():
        stages[sid] = _validate_step(sid, step, steps, ends, Path(pipe_dir))

    return Pipeline(
        version=PIPELINE_VERSION,
        run_dir=str(mapping["run_dir"]),
        steps=steps,
        start=str(mapping["start"]),
        ends=list(ends),
        inputs=validate_inputs(mapping["inputs"]),
        state_dir=mapping.get("state_dir"),
        run_id=mapping.get("run_id"),
        default_rounds=check_default_rounds(mapping.get("default_rounds", 1)),
        hooks=mapping.get("hooks") or {},
        stages=stages,
        path=Path(path).resolve() if path is not None else None,
        dir=Path(pipe_dir).resolve(),
    )


def _validate_step(
    sid: str,
    step: Any,
    steps: dict[str, Any],
    ends: list[str],
    pipe_dir: Path,
) -> Stage:
    """Validate one step and load its stage file.

    Args:
        sid: The step id.
        step: The decoded step definition.
        steps: Every step id, for resolving edges.
        ends: Every terminal state name.
        pipe_dir: The directory the stage path resolves against.

    Returns:
        The step's parsed stage file.

    Raises:
        Fail: The step violates the format, or its stage file is missing or
            malformed.
    """
    record = require_mapping(step, f"step {sid}: definition")
    for key in record:
        if key not in STEP_KEYS:
            raise Fail(f"step {sid}: unknown key {key!r}")
    for key in _REQUIRED_STEP:
        if key not in record:
            raise Fail(f"step {sid}: missing {key!r}")
    if ("when" in record) == ("end" in record):
        raise Fail(f"step {sid}: needs exactly one of when/end")
    if "end" in record and record["end"] not in ends:
        raise Fail(f"step {sid}: end {record['end']!r} not in ends")
    if "when" in record:
        declared = record["when"]
        if not declared:
            raise Fail(f"step {sid}: when must be a non-empty mapping")
        routing = require_mapping(
            declared,
            f"step {sid}: when",
            f"step {sid}: when must be a non-empty mapping",
        )
        for target in routing.values():
            check_target(sid, target, steps, ends)
    for key in ("skip_when_empty", "on_exhausted"):
        if key in record:
            check_target(sid, record[key], steps, ends)
    if "on_exhausted" in record and record["on_exhausted"] not in ends:
        raise Fail(
            f"step {sid}: on_exhausted must name an end state, "
            f"not {record['on_exhausted']!r}"
        )
    if "max_rounds" in record:
        rounds = record["max_rounds"]
        if not isinstance(rounds, int) or isinstance(rounds, bool) or rounds <= 0:
            raise Fail(f"step {sid}: max_rounds must be a positive int")
    bindings = require_mapping(
        record["bindings"],
        f"step {sid}: bindings",
        f"step {sid}: bindings must be a mapping",
    )
    if "snapshot" in record:
        snapshot = maybe_record(record["snapshot"] or {})
        if snapshot is None or set(snapshot) != {"from", "to"}:
            raise Fail(f"step {sid}: snapshot needs exactly from/to")
        if not all(isinstance(snapshot[key], str) for key in ("from", "to")):
            raise Fail(f"step {sid}: snapshot needs exactly from/to")

    stage_path = (pipe_dir / str(record["stage"])).resolve()
    if not stage_path.is_file():
        raise Fail(f"step {sid}: stage file missing: {stage_path}")
    stage = load_stage(stage_path)
    check_bindings(sid, record, stage)
    for name, src in bindings.items():
        check_source(sid, name, src, steps)
    return stage


__all__ = [
    "PIPELINE_VERSION",
    "STEP_KEYS",
    "TOP_KEYS",
    "InputSpec",
    "Pipeline",
    "load",
    "validate",
]
