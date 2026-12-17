# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Runs of one pipeline that share a rotation file must not lose each other's slots.

Source: rotation.update_rotation. Writing a run's whole count map back let the
last writer erase another run's slots (glide issue filed with this change).
"""

from __future__ import annotations

import threading
from pathlib import Path

from glide.rotation import load_rotation, save_rotation, update_rotation


def test_two_runs_that_each_consume_one_slot_record_two(tmp_path: Path) -> None:
    """Both consumptions survive, whichever run saves last."""
    save_rotation(tmp_path, "rk", {})
    base_a = load_rotation(tmp_path, "rk")
    base_b = load_rotation(tmp_path, "rk")
    update_rotation(tmp_path, "rk", {"s": 1}, base_a)
    update_rotation(tmp_path, "rk", {"s": 1}, base_b)
    assert load_rotation(tmp_path, "rk") == {"s": 2}


def test_a_stale_run_never_rewinds_the_durable_count(tmp_path: Path) -> None:
    """A run that consumed nothing new leaves the durable count where it is."""
    save_rotation(tmp_path, "rk", {"s": 5})
    update_rotation(tmp_path, "rk", {"s": 3}, {"s": 3})
    assert load_rotation(tmp_path, "rk") == {"s": 5}


def test_concurrent_runs_keep_every_slot(tmp_path: Path) -> None:
    """Eight runs, each consuming 25 slots from its own base, keep all 200."""
    save_rotation(tmp_path, "rk", {})
    errors: list[BaseException] = []

    def one_run() -> None:
        try:
            for count in range(1, 26):
                update_rotation(tmp_path, "rk", {"s": count}, {"s": count - 1})
        except BaseException as err:  # noqa: BLE001 - reported below
            errors.append(err)

    threads = [threading.Thread(target=one_run) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    assert not errors
    assert load_rotation(tmp_path, "rk") == {"s": 200}
