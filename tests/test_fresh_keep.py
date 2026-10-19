# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A ``--fresh`` retry and a plain resume keep the owner's edited map.

Source: ``glide/runner_app.py``, ``glide/plankeep.py``. The map is preserved
through a terminal retry, restored from the staged copy after a crash, and a
map matching the driver's own snapshot still re-decides. Split from
``tests/test_live_edit.py`` for the line limit.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from builders import HARNESS_A, HARNESS_B, write_stage
from conftest import run_args, run_for, stub_engine
from glide.cliparse import EXIT_CONFIG, EXIT_OK
from glide.pipeline import load
from glide.plankeep import preserve_owner_edit, staged_path
from glide.planstore import DRIVER_FILENAME
from glide.run import Run
from glide.runner_app import execute
from steps import one_step


class TestMissingMapOnResume:
    """A resume whose map vanished stops; absence without a resume is a new run."""

    def _snapshot(self) -> str:
        """Return a minimal valid resume snapshot."""
        return json.dumps(
            {
                "current": "s",
                "outputs": {},
                "visits": {},
                "harness_use": {},
                "prev_step": None,
                "transcript": [],
                "events": [],
            }
        )

    def test_a_resume_with_a_missing_map_stops_with_the_fix_line(
        self,
        build: Any,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """The map cannot silently be re-decided after part of the run went."""
        run = run_for(build({"s": one_step()}))
        (run.run_dir / "resume.json").write_text(self._snapshot())
        assert execute(run, run_args(resume=True)) == EXIT_CONFIG
        payload = capsys.readouterr().out
        assert (
            "harness map is missing" in payload
            and "add --replan to re-decide" in payload
        )

    def test_a_plain_resume_after_a_crash_repairs_from_the_staged_copy(
        self, build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The staged edit is restored instead of steering into --replan."""
        path = build({"s": one_step()})
        write_stage(
            path.parent / "stages",
            "s.md",
            harnesses=[HARNESS_A, HARNESS_B],
            placeholders=["X"],
        )
        stub_engine(monkeypatch)
        run = run_for(path)
        assert execute(run, run_args()) == EXIT_OK
        plan_file = run.run_dir / "harnesses.json"
        edited = json.loads(plan_file.read_text())
        edited["steps"]["s"].pop("display")
        edited["steps"]["s"]["harness"] = HARNESS_B
        plan_file.write_text(json.dumps(edited))
        # The fresh keep staged the owner bytes; the process then crashed
        # between the archive and the save, leaving a bare run directory.
        assert preserve_owner_edit(run.run_dir, fresh=True) is not None
        import shutil

        shutil.rmtree(run.run_dir)
        run.run_dir.mkdir()
        (run.run_dir / "resume.json").write_text(self._snapshot())

        seen = stub_engine(monkeypatch)
        assert execute(run, run_args(resume=True)) == EXIT_OK

        kept = json.loads((run.run_dir / "harnesses.json").read_text())
        assert kept["steps"]["s"]["harness"] == HARNESS_B
        assert kept["steps"]["s"]["display"] == "Beta Two"
        assert seen == [HARNESS_B]
        assert not staged_path(run.run_dir).exists()

    def test_replan_re_decides_a_missing_map(
        self, build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """``--replan`` is the documented way past the missing-map stop."""
        path = build({"s": one_step()})
        run = run_for(path)
        (run.run_dir / "resume.json").write_text(self._snapshot())
        seen = stub_engine(monkeypatch)
        assert execute(run, run_args(resume=True, replan=True)) == EXIT_OK
        assert (run.run_dir / "harnesses.json").exists()
        assert seen == [HARNESS_A]

    def test_a_missing_map_without_a_resume_is_a_new_run(
        self, build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Nothing to resume means the run plans and creates its own map."""
        seen = stub_engine(monkeypatch)
        run = run_for(build({"s": one_step()}))
        assert execute(run, run_args()) == EXIT_OK
        assert (run.run_dir / "harnesses.json").exists()
        assert seen == [HARNESS_A]


class TestStartUpRace:
    """A second writer that wins the create is re-read, never replaced."""

    def test_the_loser_of_the_create_uses_the_winner(
        self, build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A real thread writes during start-up; the run honors its map."""
        import threading

        from glide.plan import plan_harnesses
        from glide.planstore import create_plan as real_create

        path = build({"s": one_step()})
        write_stage(
            path.parent / "stages",
            "s.md",
            harnesses=[HARNESS_A, HARNESS_B],
            placeholders=["X"],
        )
        seen = stub_engine(monkeypatch)
        run = run_for(path)

        # A concurrent process decided its own map first, from rotation
        # offset 1, so it names a different id than this run's own decision.
        scratch_dir = path.parent / "scratch"
        scratch_dir.mkdir()
        scratch = Run(
            load(path), path.parent, {"run_number": 1}, scratch_dir, path.parent, "rk"
        )
        winner, _changed = plan_harnesses(
            scratch, offsets={"s": 1}, lookup=lambda name: f"/stub/{name}"
        )
        winner_text = json.dumps(winner)
        wrote = threading.Event()

        def writer() -> None:
            (run.run_dir / "harnesses.json").write_text(winner_text)
            (run.run_dir / "harnesses.driver.json").write_text(winner_text)
            wrote.set()

        def racing_create(run_dir: Path, plan: dict[str, Any]) -> bool:
            thread = threading.Thread(target=writer)
            thread.start()
            thread.join(timeout=10)
            return real_create(run_dir, plan)

        monkeypatch.setattr("glide.runner_app.create_plan", racing_create)
        assert execute(run, run_args()) == EXIT_OK

        # The race was lost and the retry path ran: the winner's map is what
        # the invocation used, and the winner's bytes were never replaced.
        assert wrote.is_set()
        assert seen == [winner["steps"]["s"]["harness"]]
        assert (run.run_dir / "harnesses.json").read_text() == winner_text


class TestFreshKeepsOwnerEdit:
    """A ``--fresh`` retry restores an owner-edited map, filling only gaps."""

    def _run_once_with_an_edit(
        self, build: Any, monkeypatch: Any
    ) -> tuple[Run, dict[str, Any]]:
        """Run once to completion, then edit only the harness id."""
        path = build({"s": one_step()})
        write_stage(
            path.parent / "stages",
            "s.md",
            harnesses=[HARNESS_A, HARNESS_B],
            placeholders=["X"],
        )
        stub_engine(monkeypatch)
        run = run_for(path)
        assert execute(run, run_args()) == EXIT_OK
        plan_file = run.run_dir / "harnesses.json"
        edited = json.loads(plan_file.read_text())
        edited["steps"]["s"].pop("display")
        edited["steps"]["s"]["harness"] = HARNESS_B
        plan_file.write_text(json.dumps(edited))
        return run, edited

    def test_the_retry_keeps_the_edited_id(
        self, build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The new directory keeps the edit, fills the gap, and invokes it."""
        run, _edited = self._run_once_with_an_edit(build, monkeypatch)
        seen = stub_engine(monkeypatch)
        assert execute(run, run_args(fresh=True)) == EXIT_OK
        kept = json.loads((run.run_dir / "harnesses.json").read_text())
        assert kept["steps"]["s"]["harness"] == HARNESS_B
        assert kept["steps"]["s"]["display"] == "Beta Two"
        assert seen == [HARNESS_B]
        assert not staged_path(run.run_dir).exists()
        assert (run.run_dir / DRIVER_FILENAME).exists()

    def test_a_crash_before_the_restore_repairs_from_the_staged_copy(
        self, build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The staged bytes survive the archive and restore on the next try."""
        run, _edited = self._run_once_with_an_edit(build, monkeypatch)
        assert preserve_owner_edit(run.run_dir, fresh=True) is not None
        import shutil

        shutil.rmtree(run.run_dir)
        seen = stub_engine(monkeypatch)
        assert execute(run, run_args(fresh=True)) == EXIT_OK
        kept = json.loads((run.run_dir / "harnesses.json").read_text())
        assert kept["steps"]["s"]["harness"] == HARNESS_B
        assert seen == [HARNESS_B]

    def test_a_fresh_keep_holds_the_last_good_harness_on_an_unknown_id(
        self,
        build: Any,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """A typo'd owner edit on the keep path warns once and holds it.

        The keep path is where an owner edit meets a terminal retry, so the
        sidecar hold from C3 applies here exactly as on a plain resume.
        """
        path = build({"s": one_step()})
        write_stage(
            path.parent / "stages",
            "s.md",
            harnesses=[HARNESS_A, HARNESS_B],
            placeholders=["X"],
        )
        stub_engine(monkeypatch)
        run = run_for(path)
        assert execute(run, run_args()) == EXIT_OK
        plan_file = run.run_dir / "harnesses.json"
        edited = json.loads(plan_file.read_text())
        edited["steps"]["s"]["harness"] = "nosuchcli:ghost/model"
        plan_file.write_text(json.dumps(edited))
        seen = stub_engine(monkeypatch)
        assert execute(run, run_args(fresh=True)) == EXIT_OK
        kept = json.loads((run.run_dir / "harnesses.json").read_text())
        assert kept["steps"]["s"]["harness"] == HARNESS_A
        assert seen == [HARNESS_A]
        err = capsys.readouterr().err
        assert err.count("not a known harness id") == 1
        assert "nosuchcli:ghost/model" in err

    def test_an_unedited_map_still_re_decides(
        self, build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A map matching the driver's snapshot re-decides from the rotation."""
        path = build({"s": one_step()})
        write_stage(
            path.parent / "stages",
            "s.md",
            harnesses=[HARNESS_A, HARNESS_B],
            placeholders=["X"],
        )
        stub_engine(monkeypatch)
        run = run_for(path)
        assert execute(run, run_args()) == EXIT_OK
        seen = stub_engine(monkeypatch)
        assert execute(run, run_args(fresh=True)) == EXIT_OK
        fresh = json.loads((run.run_dir / "harnesses.json").read_text())
        # Run one accepted A, so the rotation counter moved to 1 and the fresh
        # decision lands on B — proof the map was re-decided, not kept.
        assert fresh["steps"]["s"]["harness"] == HARNESS_B
        assert seen == [HARNESS_B]
