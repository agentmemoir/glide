# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The post_step hook is told the route each step took.

Source: ``glide/router.py`` passes the route to the ``post_step`` hook, which
reads it as ``GLIDE_ROUTED_TO``. ``glide/routedecide.py`` records the route on
the event, not in the decision it returns, so the hook was told ``None``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from builders import ledger_of, stub_invoke
from glide.hooks import resolve_hooks
from glide.router import drive
from steps import one_step
from test_authority import build_run

# Each post_step call appends "<step> <route>" to a file in the run directory.
RECORD = 'printf "%s %s\\n" "$GLIDE_STEP" "$GLIDE_ROUTED_TO"'
HOOK = ["sh", "-c", f'{RECORD} >> "$GLIDE_RUN_DIR/hooked.txt"']
# JSON is valid YAML, so the argument list is written as a JSON array.
HOOKS_YAML = f"hooks:\n  post_step: {json.dumps(HOOK)}\n"


def hooked_run(build: Any, tmp_path: Path, steps: dict[str, Any], **kwargs: Any) -> Any:
    """Return a run over ``steps`` whose post_step hook really runs.

    ``build_run`` gives the run no hook set, so the declared hooks are resolved
    here.

    Args:
        build: The pipeline-builder fixture.
        tmp_path: The per-test temp directory.
        steps: Step id to its definition.
        **kwargs: Forwarded to ``build_run``, for ``ends`` and the like.

    Returns:
        The run.
    """
    run = build_run(build, steps, tmp_path, extra=HOOKS_YAML, **kwargs)
    run.hooks = resolve_hooks(run.pipe.hooks)
    return run


def hooked_routes(run: Any) -> list[tuple[str, str]]:
    """Return the (step, route) of each post_step call, in order.

    Args:
        run: The run whose hook wrote its record.

    Returns:
        The pairs.
    """
    pairs: list[tuple[str, str]] = []
    for line in (run.run_dir / "hooked.txt").read_text().splitlines():
        step, route = line.split(" ")
        pairs.append((step, route))
    return pairs


def ledger_routes(run: Any) -> dict[str, str]:
    """Return the route that each step's ledger entry records.

    Args:
        run: The run whose ledger to read.

    Returns:
        Step id to route.
    """
    entries = ledger_of(run.run_dir)["steps"]
    return {sid: str(entry["routed_to"]) for sid, entry in entries.items()}


class TestPostStepRoute:
    """The route the hook is told is the route the step took."""

    def test_an_edge_and_an_end(self, build: Any, tmp_path: Path) -> None:
        """A normal completion: ``a`` routes by edge, and ``b`` ends the run."""
        steps = {
            "a": {"record_as": "A", "bindings": {"X": "work"}, "when": {"A_DONE": "b"}},
            "b": {"record_as": "B", "bindings": {"X": "work"}, "end": "completed"},
        }
        run = hooked_run(build, tmp_path, steps)
        drive(run, run.pipe, stub_invoke({"a": "A_DONE", "b": "B_DONE"}))
        assert hooked_routes(run) == [("a", "b"), ("b", "completed")]
        assert ledger_routes(run) == dict(hooked_routes(run))

    def test_a_skip(self, build: Any, tmp_path: Path) -> None:
        """An empty artifact skips ``s`` to ``done``, and the hook is told so."""
        steps = {
            "s": one_step(require_file="f.json", skip_when_empty="done"),
            "done": {"record_as": "D", "bindings": {"X": "x"}, "end": "completed"},
        }
        run = hooked_run(build, tmp_path, steps)
        (run.run_dir / "f.json").write_text(json.dumps({"findings": []}))
        outcome = drive(run, run.pipe, stub_invoke())
        assert outcome["events"][0]["via"] == "skip"
        assert hooked_routes(run) == [("s", "done"), ("done", "completed")]
        assert ledger_routes(run) == dict(hooked_routes(run))

    def test_an_exhausted_loop(self, build: Any, tmp_path: Path) -> None:
        """At its cap a loop routes to ``on_exhausted``, and the hook is told that."""
        steps = {
            "loop": {
                "record_as": "L",
                "bindings": {"X": "work"},
                "max_rounds": 2,
                "on_exhausted": "rejected",
                "when": {"L_DONE": "loop"},
            }
        }
        run = hooked_run(
            build, steps=steps, tmp_path=tmp_path, ends=["completed", "rejected"]
        )
        outcome = drive(run, run.pipe, stub_invoke({"loop": "L_DONE"}))
        assert outcome["events"][-1]["via"] == "exhausted"
        assert hooked_routes(run) == [
            (event["step"], event["routed_to"]) for event in outcome["events"]
        ]
        assert hooked_routes(run)[-1] == ("loop", "rejected")
        assert ledger_routes(run) == dict(hooked_routes(run))
