# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The run: one pipeline execution, with all of its mutable state.

This object owns everything a single run accumulates — outputs, visit counts,
rotation offsets, the harness plan, the log of hooks that ran — and the lookups
that read it. It is deliberately a plain mutable object rather than a state
machine: the router drives it, the ledger records it, and the crash journal can
rebuild it from a pending commit. A rigid abstraction here would have to be
loosened at exactly the recovery points that matter most.

Two behaviours are easy to get wrong and are pinned here.

**A rotation slot is consumed only by an accepted completion.** A failed,
blocked, or interrupted attempt must retry the *same* harness, or a flaky step
would silently change model between attempts. The visit counter still increments,
so each attempt gets its own task and log file for forensics.

**Previewing never depends on live availability.** A dry run names the planned
harness or the stage's first declared slot, so a preview on a machine missing a
CLI still shows the real prompt rather than failing.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from glide.authority import authoritative_attempt
from glide.errors import Fail, HarnessUnavailable
from glide.harness.overlay import Overlay
from glide.hookrun import HookRecord, run_hook
from glide.hooks import HookSet
from glide.pipeline import Pipeline
from glide.plan import StepSource
from glide.rotation import load_rotation, update_rotation
from glide.runharness import HarnessLookup


class Run(HarnessLookup):
    """One pipeline execution."""

    def __init__(
        self,
        pipe: Pipeline,
        repo: Path,
        inputs: dict[str, Any],
        run_dir: Path,
        state_dir: Path,
        rotation_key: str,
        hooks: HookSet | None = None,
        overlay: Overlay | None = None,
        overlay_path: Path | None = None,
        overlay_source: str = "sibling",
    ) -> None:
        """Bind a run to a pipeline, a working directory, and its input values.

        Args:
            pipe: The validated pipeline.
            repo: The working directory the run executes against.
            inputs: The resolved input values.
            run_dir: This run's directory.
            state_dir: Where cross-run engine state lives.
            rotation_key: This pipeline's rotation key.
            hooks: The effective hook set for this run.
            overlay: The machine's harness replacements and extra names.
            overlay_path: The active overlay file, for reports.
            overlay_source: Whether the file was explicit or a sibling.
        """
        self.pipe = pipe
        self.pipe_path = pipe.path
        self.repo = Path(repo)
        self.inputs = dict(inputs)
        self.run_dir = Path(run_dir)
        self.state_dir = Path(state_dir)
        self.rotation_key = rotation_key
        self.hooks = hooks
        self.overlay = overlay
        self.overlay_path = overlay_path
        self.overlay_source = overlay_source
        self.steps = pipe.steps
        self.stages = pipe.stages
        self.run_id = self._derive_run_id()
        self.outputs: dict[str, str] = {}
        self.visits: dict[str, int] = {}
        self.harness_use: dict[str, int] = {}
        # The counts this run loaded from the durable file. A save adds only the
        # gain over them, so another run's slots survive (see update_rotation).
        self._rotation_base: dict[str, int] = {}
        # The step --from-step named, until its one rerun visit has routed.
        self.rerun_step: str | None = None
        self.prev_step: str | None = None
        # What the open visit of a snapshot step found when it first started.
        self.snapshot_visit: dict[str, Any] | None = None
        self.plan: dict[str, Any] | None = None
        self.plan_stat: tuple[int, int] | None = None
        self.persist_rotation = True
        # Once a live invocation begins, prior-step context must come from the
        # ledger rather than a planned rotation slot. A dry run turns this off,
        # because a preview has no completions to be authoritative about.
        self.require_authoritative = True
        self.hook_log: list[HookRecord] = []

    # ------------------------------------------------------------ context --

    def _derive_run_id(self) -> str:
        """Return this run's identifier.

        A pipeline may name a ``run_id`` template; otherwise the run directory's
        own name is the identifier, which is unique per run by construction.

        Returns:
            The run's identifier.
        """
        if self.pipe.run_id:
            try:
                return self.pipe.run_id.format(**self.inputs, run_dir=str(self.run_dir))
            except (KeyError, ValueError, IndexError, TypeError, AttributeError) as err:
                raise Fail(f"run_id template formats badly ({err})") from err
        return str(self.run_dir.name)

    def ctx(self, step_id: str) -> dict[str, Any]:
        """Return the rendering context for a step.

        Every declared input is available, plus the run's builtins: where the run
        lives, which step this is, and which round of it.

        Args:
            step_id: The step being rendered.

        Returns:
            The context mapping a format string is evaluated against.
        """
        return dict(
            self.inputs,
            run_id=self.run_id,
            run_dir=str(self.run_dir),
            agent=step_id,
            round=self.visits.get(step_id, 1),
            rounds=self.pipe.rounds_for(step_id),
        )

    # ----------------------------------------------------------- harness --

    # ------------------------------------------------------------ ledger --

    def prove_authority(self, step_id: str) -> dict[str, Any] | None:
        """Return a step's validated completion record, if it has one.

        Args:
            step_id: The step to look up.

        Returns:
            The ledger entry, or ``None``.

        Raises:
            Fail: The entry is malformed, tampered, or outside the run directory.
        """

        return authoritative_attempt(self.run_dir, step_id)

    def display_any(self, harness: str) -> str:
        """Return a harness id's display name from whichever stage declares it.

        A ledger written by an older pipeline may name a harness no current stage
        lists. That record must stay readable for forensics, so an unmapped id
        falls back to the raw identifier instead of failing.

        Args:
            harness: The harness id.

        Returns:
            The display name, or the raw id.
        """
        if self.plan and self.plan.get("harness_overlay"):
            for entry in self.plan["steps"].values():
                if entry["harness"] == harness:
                    return str(entry["display"])
        for stage in self.stages.values():
            if harness in stage.harness_names:
                return str(stage.display_name(harness))
        return self.overlay.names.get(harness, harness) if self.overlay else harness

    # ---------------------------------------------------------- rotation --

    def seed_rotation(self) -> None:
        """Load the durable rotation counters into memory.

        Returns:
            Nothing.
        """
        if self.persist_rotation and self.rotation_key:
            self.harness_use = load_rotation(self.state_dir, self.rotation_key)
            self._rotation_base = dict(self.harness_use)

    def merge_rotation(
        self, resumed: dict[str, Any], *, recovered_step: str | None = None
    ) -> None:
        """Max-merge the durable counters with a resume snapshot's.

        The larger count wins so a resumed run never rewinds rotation and re-picks
        a model the previous attempt already used.

        Args:
            resumed: The resume snapshot.
            recovered_step: The step a `--mark-done` recovery records. Its snapshot
                entry is the option index of the invocation that stopped, not a slot
                count, so the step keeps its durable count and no slot is consumed.

        Returns:
            Nothing.
        """
        if self.persist_rotation and self.rotation_key:
            durable = load_rotation(self.state_dir, self.rotation_key)
        else:
            durable = {}
        merged = dict(durable)
        for step_id, count in dict(resumed.get("harness_use", {})).items():
            if isinstance(count, bool) or not isinstance(count, int) or count < 0:
                continue
            merged[step_id] = max(merged.get(step_id, 0), count)
        if recovered_step is not None:
            merged[recovered_step] = durable.get(recovered_step, 0)
        self.harness_use = merged
        self._rotation_base = dict(durable)

    def restore_position(self, resumed: dict[str, Any]) -> None:
        """Take the predecessor and the open snapshot visit from a resume state."""
        self.prev_step = resumed.get("prev_step")
        self.snapshot_visit = resumed.get("snapshot_visit")

    def save_rotation(self) -> None:
        """Persist the run's rotation counters.

        A write failure fails the completion rather than warning, because
        rotation is what makes the next run pick a different model; losing it
        would repeat one silently.

        Returns:
            Nothing.
        """
        if not self.persist_rotation:
            return
        if not self.rotation_key:
            raise Fail("rotation persistence needs a key")
        self.harness_use = update_rotation(
            self.state_dir, self.rotation_key, self.harness_use, self._rotation_base
        )
        self._rotation_base = dict(self.harness_use)

    # ------------------------------------------------------------- hooks --

    def hook(self, point: str, **context: Any) -> HookRecord:
        """Run one lifecycle hook and record that it ran.

        A run built without a resolved hook set — a hermetic check driving the
        router directly — has no hooks, and every point is recorded as skipped.
        The points are still recorded, so the run's record shows which ones were
        reached.

        Args:
            point: The lifecycle point.
            **context: Context values passed through the environment.

        Returns:
            The invocation record, appended to this run's hook log.

        Raises:
            Fail: The point is unknown, or a gating hook failed.
        """
        record = run_hook(
            self.hooks or HookSet(),
            point,
            {**self.hook_context(), **context},
            cwd=self.repo,
        )
        self.hook_log.append(record)
        return record

    def hook_context(self) -> dict[str, str]:
        """Return the context every lifecycle hook is told, through the environment.

        Returns:
            The run directory, run id, and pipeline path, as strings.
        """
        return {
            "run_dir": str(self.run_dir),
            "run_id": self.run_id,
            "pipeline": str(self.pipe_path or ""),
        }

    def hook_records(self) -> list[dict[str, Any]]:
        """Return every hook invocation this run recorded.

        Returns:
            The records, in the order the points were reached.
        """
        return [record.as_json() for record in self.hook_log]


__all__ = ["HarnessUnavailable", "Run", "StepSource"]
