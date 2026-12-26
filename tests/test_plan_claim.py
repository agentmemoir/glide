# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""``harnesses.json`` is claimed by one process and is never present and empty.

Source: planstore.py (create_plan).
"""

from __future__ import annotations

import errno
import os
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path
from typing import Any

import pytest

from conftest import run_args, run_for, stub_engine
from glide.cliparse import EXIT_OK
from glide.planstore import create_plan, load_plan
from glide.runner_app import execute
from steps import one_step


class Killed(BaseException):
    """The process stops here: no handler in glide catches it."""


def _plan(harness: str) -> dict[str, Any]:
    return {"version": 1, "steps": {"s": {"harness": harness}}}


def _names(run_dir: Path) -> list[str]:
    return sorted(entry.name for entry in run_dir.iterdir())


def test_a_stop_while_the_map_is_created_does_not_stop_the_next_run(
    build: Callable[..., Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    stub_engine(monkeypatch)
    pipeline = build({"s": one_step()})
    run = run_for(pipeline)

    def stop(*_args: object, **_kwargs: object) -> None:
        raise Killed

    with monkeypatch.context() as patch:
        patch.setattr("glide.planstore.write_json_atomic", stop)
        with pytest.raises(Killed):
            execute(run, run_args())

    assert not (run.run_dir / "harnesses.json").exists()
    assert execute(run_for(pipeline), run_args()) == EXIT_OK


def test_two_starts_at_once_claim_the_map_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    barrier = threading.Barrier(2, timeout=10)
    real_link = os.link

    def link_together(source: Path, target: Path) -> None:
        barrier.wait()
        real_link(source, target)

    monkeypatch.setattr(os, "link", link_together)
    plans = [_plan("first"), _plan("second")]
    with ThreadPoolExecutor(max_workers=2) as pool:
        won = list(pool.map(partial(create_plan, tmp_path), plans))

    assert sorted(won) == [False, True]
    assert load_plan(tmp_path) == plans[won.index(True)]
    assert _names(tmp_path) == ["harnesses.driver.json", "harnesses.json"]


def test_a_filesystem_without_hard_links_still_creates_the_map_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_links(*_args: object) -> None:
        raise OSError(errno.ENOTSUP, "Operation not supported")

    monkeypatch.setattr(os, "link", no_links)

    assert create_plan(tmp_path, _plan("first"))
    assert not create_plan(tmp_path, _plan("second"))
    assert load_plan(tmp_path) == _plan("first")
    assert _names(tmp_path) == ["harnesses.driver.json", "harnesses.json"]
