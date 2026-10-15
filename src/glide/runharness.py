# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""How a run resolves which harness runs a step.

Split out of :class:`glide.run.Run` because it is a self-contained question with
its own traps, all of which have bitten before:

* **One harness per step, for the whole run.** The plan is read, never re-decided,
  at invoke time. A retry or a later round of a loop must not switch models.
* **A preview never depends on live availability.** A dry run on a machine missing
  a CLI still has to render the real prompt.
* **The plan's skips are reported, not silently applied.** An operator seeing a
  stage run a model that is not the head of its list needs to know which entries
  were walked over and why.
* **Rotation advances only on acceptance.** :meth:`harness_for` peeks without
  consuming, so attributing already-finished work never shifts the counter.

The attributes this mixin reads are declared here rather than reached for with
``getattr``. That is what lets a type checker verify the lookups, and it keeps the
contract between the mixin and :class:`glide.run.Run` written down in one place.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from glide.harness.overlay import Overlay
from glide.harness.registry import binary_for, is_harness_available


class HarnessLookup:
    """Harness resolution for a run, mixed into :class:`glide.run.Run`."""

    # Declared, not fetched. A `getattr` here would hide a rename from the checker.
    steps: dict[str, dict[str, Any]]
    stages: dict[str, Any]
    harness_use: dict[str, int]
    plan: dict[str, Any] | None
    persist_rotation: bool
    rotation_key: str
    repo: Path
    run_dir: Path
    run_id: str
    pipe_path: Path | None
    overlay: Overlay | None

    def display_name(self, step_id: str, harness: str) -> str:
        """Return a harness id's display name, as this step's stage declares it.

        Args:
            step_id: The step whose stage file owns the name.
            harness: The harness id.

        Returns:
            The display name, or the raw id when the stage does not declare one.
        """
        if self.plan and self.plan.get("harness_overlay"):
            entry = self.plan["steps"].get(step_id)
            if entry and entry["harness"] == harness:
                return str(entry["display"])
        stage: Any = self.stages[step_id]
        if self.overlay and harness not in stage.harness_names:
            return self.overlay.names.get(harness, harness)
        return str(stage.display_name(harness))

    def harnesses(self, step_id: str) -> list[str]:
        """Return a step's declared harness ids, in rotation order.

        Args:
            step_id: The step to look at.

        Returns:
            The harness ids. The order is the stage file's rotation order, which
            is the only place that order is declared.
        """
        if self.overlay and step_id in self.overlay.stages:
            return list(self.overlay.stages[step_id])
        stage: Any = self.stages[step_id]
        return [str(item) for item in stage.harnesses]

    def options(
        self, step_id: str, lookup: Callable[[str], str | None]
    ) -> list[dict[str, Any]]:
        """Return a step's harness options with live availability.

        Args:
            step_id: The step to look at.
            lookup: The ``which`` implementation to use.

        Returns:
            One option mapping per declared harness id.
        """
        return [
            {
                "harness": str(harness),
                "display": self.display_name(step_id, harness),
                "binary": binary_for(harness),
                "available": is_harness_available(harness, lookup),
            }
            for harness in self.harnesses(step_id)
        ]

    def preview_harness(self, step_id: str) -> str:
        """Return the harness a preview should name.

        Args:
            step_id: The step being previewed.

        Returns:
            The planned harness once a plan exists, else the stage's first
            declared slot. Neither depends on live availability, so a preview on
            a machine missing a CLI still renders the real prompt rather than
            failing.
        """
        entry = (self.plan or {}).get("steps", {}).get(step_id)
        if entry:
            return str(entry["harness"])
        return self.harnesses(step_id)[0]

    def harness_for(self, step_id: str) -> str:
        """Return a step's harness without consuming anything.

        Used for attributing work that already finished. It reports the saved
        plan rather than probing the live PATH, because the saved plan is what the
        run decided and the router invokes from that same map.

        Args:
            step_id: The step to look at.

        Returns:
            The harness id.
        """
        entry = (self.plan or {}).get("steps", {}).get(step_id)
        if entry:
            return str(entry["harness"])
        declared = self.harnesses(step_id)
        return declared[self.harness_use.get(step_id, 0) % len(declared)]

    def select_harness(
        self, step_id: str
    ) -> tuple[str, list[tuple[str, str]], int, int]:
        """Return the planned harness for a step, with its skips and counters.

        Args:
            step_id: The step being invoked.

        Returns:
            The harness id; the ``(harness, missing_binary)`` pairs the
            availability walk passed over; the planned index, recorded in the
            pre-invocation resume state so a retry and an operator recovery both
            reproduce the same harness; and the counter the *accepted* invocation
            persists, which accounts for the skips.

        Raises:
            Fail: The step is unknown.
            HarnessUnavailable: Nothing for this step is installed. Raised before
                any task, log, or ledger file exists.
        """
        plan = self.plan or self.ensure_plan()
        entry: dict[str, Any] = plan["steps"][step_id]
        skipped = [
            (item["harness"], item["missing_binary"])
            for item in entry.get("skipped", [])
        ]
        return (
            str(entry["harness"]),
            skipped,
            int(entry["index"]),
            int(entry["next_count"]),
        )

    def ensure_plan(
        self,
        offsets: dict[str, int] | None = None,
        lookup: Callable[[str], str | None] | None = None,
    ) -> dict[str, Any]:
        """Return the run's harness map, building it in memory on first use.

        The CLI decides and saves the map before the job starts. A caller that
        drives a run directly — the hermetic checks — gets the same map here,
        built once for the whole run from the offsets already loaded.

        Args:
            offsets: Rotation offsets for steps that need a decision.
            lookup: The ``which`` implementation to use.

        Returns:
            The plan.
        """
        from glide.harness.registry import default_lookup
        from glide.plan import plan_harnesses

        if self.plan is None:
            chosen = offsets if offsets is not None else dict(self.harness_use)
            self.plan, _changed = plan_harnesses(
                self, offsets=chosen, lookup=lookup or default_lookup
            )
        return self.plan


__all__ = ["HarnessLookup"]
