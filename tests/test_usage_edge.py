# Copyright 2026 Agent Memoir Developers (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Edge cases for the normalised usage record: non-finite numbers and slugs."""

from __future__ import annotations

import json
from pathlib import Path

from glide.harness.usage import CallUsage, Usage, as_float, as_int, usage_line
from glide.harness.usage_cmd import cmd_project_slug


class TestNonFiniteCoercion:
    """Infinity and NaN must never escape as telemetry."""

    def test_as_int_rejects_infinity(self) -> None:
        """int(inf) raises OverflowError, which must become zero."""
        assert as_int(float("inf")) == 0
        assert as_int(float("-inf")) == 0
        assert as_int("Infinity") == 0

    def test_as_int_rejects_nan(self) -> None:
        """int(nan) raises ValueError, which must become zero."""
        assert as_int(float("nan")) == 0

    def test_as_float_rejects_non_finite(self) -> None:
        """An infinite cost is not a bill."""
        assert as_float(float("inf")) == 0.0
        assert as_float(float("-inf")) == 0.0
        assert as_float(float("nan")) == 0.0
        assert as_float("Infinity") == 0.0
        assert as_float("nan") == 0.0

    def test_call_from_mapping_with_infinity_is_safe(self) -> None:
        """A CLI row containing Infinity yields an empty record, not a raise."""
        from glide.harness.usage import call_from_mapping

        call = call_from_mapping({"tokens": {"input": float("inf")}})
        assert call.input_tokens == 0
        call = call_from_mapping({"costUsd": float("inf")})
        assert call.cost == 0.0

    def test_usage_line_is_valid_json_with_infinite_cost(self) -> None:
        """The on-disk line must parse under strict JSON, never emit Infinity."""
        line = usage_line(Usage((CallUsage(input_tokens=1, cost=float("inf")),)))
        assert "Infinity" not in line
        payload = json.loads(line)
        assert payload["total"]["cost"] == 0.0
        assert payload["calls"][0]["cost"] == 0.0


class TestSlugCase:
    """Capitals fold to lowercase; symlinks resolve to the real path."""

    def test_capitals_survive_as_lowercase(self, tmp_path: Path) -> None:
        """Folding, not dashing, is what makes the mixed-case fixture match."""
        assert cmd_project_slug(Path("/srv/Work/Proj")) == "srv-work-proj"

    def test_symlinked_dirs_share_a_slug(self, tmp_path: Path) -> None:
        """The CLI writes under the real path, so the slug must too."""
        real = tmp_path / "real"
        real.mkdir()
        linked = tmp_path / "link"
        try:
            linked.symlink_to(real, target_is_directory=True)
        except OSError:
            return
        assert cmd_project_slug(linked) == cmd_project_slug(real)
