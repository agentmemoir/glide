# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""How a run resolves which harness runs a step.

Split out of :class:`glide.run.Run` because it is a self-contained question with
its own traps, all of which have bitten before:

* **One harness per step, for the whole invocation.** The saved map is read,
  never re-decided, at invoke time. A retry or a later round of a loop must not
  switch models on its own — but an owner's edit of the map takes effect at the
  next step boundary: :meth:`refresh_plan` re-reads the entry for the step
  about to run when the file changed, and the process never writes it back.
* **A preview never depends on live availability.** A dry run on a machine missing
  a CLI still has to render the real prompt.
* **The plan's skips are reported, not silently applied.** An operator seeing a
  stage run a model that is not the head of its list needs to know which entries
  were walked over and why.
* **Rotation advances only on acceptance.** Nothing consumes a slot before the
  invocation is accepted, so attributing already-finished work never shifts the
  counter, and a retry always re-runs the same model.

The attributes this mixin reads are declared here rather than reached for with
``getattr``. That is what lets a type checker verify the lookups, and it keeps the
contract between the mixin and :class:`glide.run.Run` written down in one place.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from glide.examine import is_file
from glide.harness.overlay import Overlay
from glide.harness.registry import binary_for, harness_lookup, is_harness_available
from glide.planstore import plan_path


class HarnessLookup:
    """Harness resolution for a run, mixed into :class:`glide.run.Run`."""

    # Declared, not fetched. A `getattr` here would hide a rename from the checker.
    steps: dict[str, dict[str, Any]]
    stages: dict[str, Any]
    harness_use: dict[str, int]
    plan: dict[str, Any] | None
    plan_stat: tuple[int, int] | None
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
        return self._options(step_id, self.harnesses(step_id), lookup)

    def declared_options(
        self, step_id: str, lookup: Callable[[str], str | None]
    ) -> list[dict[str, Any]]:
        """Return an option for every id the overlay or the stage file lists.

        An overlay replaces the stage file's list for a decision. A saved map may
        still name an id from either one, and from nowhere else.

        Args:
            step_id: The step to look at.
            lookup: The ``which`` implementation to use.

        Returns:
            One option mapping per id, the overlay's list first.
        """
        stage: Any = self.stages[step_id]
        ids = [*self.harnesses(step_id), *(str(item) for item in stage.harnesses)]
        return self._options(step_id, list(dict.fromkeys(ids)), lookup)

    def _options(
        self, step_id: str, ids: list[str], lookup: Callable[[str], str | None]
    ) -> list[dict[str, Any]]:
        return [
            {
                "harness": harness,
                "display": self.display_name(step_id, harness),
                "binary": binary_for(harness),
                "available": is_harness_available(harness, lookup),
            }
            for harness in ids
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

    def mark_plan_stat(self) -> None:
        """Record the plan file's identity, so a later round re-reads on change."""
        path = plan_path(self.run_dir)
        if path is None or not is_file(path, "harness plan"):
            self.plan_stat = None
            return
        stat = path.stat()
        self.plan_stat = (stat.st_mtime_ns, stat.st_size)

    def refresh_plan(
        self, step_id: str, lookup: Callable[[str], str | None] | None = None
    ) -> None:
        """Re-read the saved plan's entry for one step when the file changed.

        An owner may edit ``harnesses.json`` between two rounds of a loop, while
        the run is live. The edit takes effect at the step boundary: the next
        invocation of the step derives its entry from the edited map, and this
        process never writes the file back. A bad re-read stops with the same
        one line a start-up read raises, and so does an id the run does not
        declare for the step; an unknown id holds the entry this step already
        ran with, and stops when there is none.

        Args:
            step_id: The step about to be invoked.
            lookup: The ``which`` implementation; defaults to the engine's PATH
                lookup.
        """
        from glide.jsonio import maybe_record
        from glide.plan import saved_options
        from glide.planentry import planned_entry
        from glide.planstore import load_plan, plan_path

        path = plan_path(self.run_dir)
        if path is None or not is_file(path, "harness plan"):
            return
        stat = path.stat()
        identity = (stat.st_mtime_ns, stat.st_size)
        if identity == self.plan_stat:
            return
        self.plan_stat = identity
        if self.plan is None:
            return
        saved = load_plan(self.run_dir)
        if saved is None:
            # The map vanished mid-run: keep the entry this step already ran.
            return
        lk = lookup or harness_lookup
        saved_steps = maybe_record(saved.get("steps")) or {}
        overlay_plan = bool(self.plan.get("harness_overlay"))
        options = saved_options(self, step_id, saved_steps, lk, overlay_plan)
        planned = planned_entry(
            step_id,
            options,
            self.harness_use.get(step_id, 0),
            saved_steps.get(step_id),
            lk,
            label=str(path),
            hold=maybe_record(self.plan["steps"].get(step_id)),
            declared=self.declared_options(step_id, lk),
        )
        self.plan["steps"][step_id] = planned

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
        # A count never moves backwards: a saved entry's next_count is index + 1,
        # which can sit below the rotation this run already holds.
        return (
            str(entry["harness"]),
            skipped,
            int(entry["index"]),
            max(int(entry["next_count"]), self.harness_use.get(step_id, 0)),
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
            lookup: The ``which`` implementation; defaults to the engine's PATH
                lookup.

        Returns:
            The plan.
        """
        from glide.plan import plan_harnesses

        if self.plan is None:
            chosen = offsets if offsets is not None else dict(self.harness_use)
            self.plan, _changed = plan_harnesses(
                self, offsets=chosen, lookup=lookup or harness_lookup
            )
            self.mark_plan_stat()
        return self.plan


__all__ = ["HarnessLookup"]
