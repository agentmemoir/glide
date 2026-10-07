# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The hermetic harness check: every adapter's launch shape.

``check_launch_shapes`` runs inside ``glide selftest`` on every operator's
machine, so a drift in a provider's launch command would surface as red output
for them. This pins the whole set green without a machine.
"""

from __future__ import annotations

from glide.staticcheck import check_launch_shapes


def test_every_adapter_launch_shape_passes() -> None:
    """Every shape check reports ok, or an engine change broke a launch."""
    results = check_launch_shapes()
    assert results
    assert [item for item in results if item["ok"] is not True] == []
