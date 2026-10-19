# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The driver never writes over an owner's edit of ``harnesses.json``.

Source: ``glide/runner_app.py``, ``glide/planstore.py``. The map is written
only where the rules allow — a new map, ``--customize-harness``, or a
``--fresh`` decision — and every write also records a sidecar snapshot of the
bytes the driver wrote. A ``--fresh`` retry keeps an owner-edited map, filling
only its missing fields; an unedited map keeps today's re-decide.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from builders import HARNESS_A, HARNESS_B, stub_invoke, write_stage
from glide.cliparse import EXIT_CONFIG, EXIT_OK, EXIT_TERMINAL
from glide.pipeline import load
from glide.plankeep import preserve_owner_edit, staged_path
from glide.planstore import DRIVER_FILENAME
from glide.run import Run
from glide.runner_app import execute
from steps import one_step


def _invoke(seen: list[str]) -> Any:
    """Build an invoke stub that records each harness it ran, then signals."""
    base = stub_invoke({"s": "S_DONE"})

    def invoke(harness: str, *args: Any, **kwargs: Any) -> tuple[str, dict[str, Any]]:
        seen.append(harness)
        return base(harness, *args, **kwargs)

    return invoke


def _run(path: Path) -> Run:
    """Return a run over the built pipeline, with its own run directory."""
    pipe = load(path)
    root = path.parent
    run_dir = root / "rd"
    run_dir.mkdir(exist_ok=True)
    return Run(pipe, root, {"run_number": 1}, run_dir, root, "rk")


def _args(**overrides: Any) -> SimpleNamespace:
    """Return the CLI arguments one execute tick reads."""
    return SimpleNamespace(
        fresh=overrides.pop("fresh", False), customize_harness=False, **overrides
    )


def _stub_engine(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Stub the PATH lookup and the harness invocation, and return the recorder."""

    def stub_lookup(name: str) -> str:
        """Report every stub binary as installed."""
        return f"/stub/{name}"

    monkeypatch.setattr("glide.runner_app._lookup", lambda: stub_lookup)
    seen: list[str] = []
    monkeypatch.setattr("glide.invoke.invoke", _invoke(seen))
    return seen


class TestNoWriteBack:
    """A saved map is never replaced by the driver."""

    def test_a_run_leaves_the_saved_bytes_untouched(
        self, build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The second run over an existing map writes nothing."""
        path = build({"s": one_step()})
        _stub_engine(monkeypatch)
        run = _run(path)
        assert execute(run, _args()) == EXIT_OK
        saved = (run.run_dir / "harnesses.json").read_bytes()
        (run.run_dir / "run.json").unlink()
        assert execute(run, _args()) == EXIT_OK
        assert (run.run_dir / "harnesses.json").read_bytes() == saved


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
        run = _run(build({"s": one_step()}))
        (run.run_dir / "resume.json").write_text(self._snapshot())
        assert execute(run, _args(resume=True)) == EXIT_CONFIG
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
        _stub_engine(monkeypatch)
        run = _run(path)
        assert execute(run, _args()) == EXIT_OK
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

        seen = _stub_engine(monkeypatch)
        assert execute(run, _args(resume=True)) == EXIT_OK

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
        run = _run(path)
        (run.run_dir / "resume.json").write_text(self._snapshot())
        seen = _stub_engine(monkeypatch)
        assert execute(run, _args(resume=True, replan=True)) == EXIT_OK
        assert (run.run_dir / "harnesses.json").exists()
        assert seen == [HARNESS_A]

    def test_a_missing_map_without_a_resume_is_a_new_run(
        self, build: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Nothing to resume means the run plans and creates its own map."""
        seen = _stub_engine(monkeypatch)
        run = _run(build({"s": one_step()}))
        assert execute(run, _args()) == EXIT_OK
        assert (run.run_dir / "harnesses.json").exists()
        assert seen == [HARNESS_A]


class TestRoundEdit:
    """An edit between two rounds takes effect at the round boundary."""

    def test_round_one_keeps_the_old_id_and_round_two_runs_the_edit(
        self,
        build: Any,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The running process honors the edit and never writes the file back."""
        steps = {
            "loop": {
                "record_as": "L",
                "bindings": {"X": "work"},
                "max_rounds": 2,
                "on_exhausted": "rejected",
                "when": {"L_DONE": "loop"},
            }
        }
        path = build(steps, ends=["completed", "rejected"])
        write_stage(
            path.parent / "stages",
            "loop.md",
            harnesses=[HARNESS_A, HARNESS_B],
            placeholders=["X"],
        )
        _stub_engine(monkeypatch)
        run = _run(path)
        seen: list[str] = []
        base = stub_invoke({"loop": "L_DONE"})
        plan_file = run.run_dir / "harnesses.json"
        edited: dict[str, Any] = {}

        def invoke(
            harness: str,
            task_path: Path,
            log_path: Path,
            *,
            sid: str | None = None,
            nonce: str | None = None,
            **kwargs: Any,
        ) -> tuple[str, dict[str, Any]]:
            seen.append(harness)
            if len(seen) == 1:
                # The owner edits only the harness id while round one runs.
                record = json.loads(plan_file.read_text())
                record["steps"]["loop"]["harness"] = HARNESS_B
                edited.update(record)
                plan_file.write_text(json.dumps(record))
            return base(harness, task_path, log_path, sid=sid, nonce=nonce, **kwargs)

        monkeypatch.setattr("glide.invoke.invoke", invoke)
        assert execute(run, _args()) == EXIT_TERMINAL

        assert seen == [HARNESS_A, HARNESS_B]
        outcome = json.loads((run.run_dir / "run.json").read_text())
        by_round = [event["harness"] for event in outcome["events"]]
        assert by_round == [HARNESS_A, HARNESS_B]
        # No write-back: the file's bytes are exactly the owner's edit.
        assert json.loads(plan_file.read_text()) == edited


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
        seen = _stub_engine(monkeypatch)
        run = _run(path)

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
        assert execute(run, _args()) == EXIT_OK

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
        _stub_engine(monkeypatch)
        run = _run(path)
        assert execute(run, _args()) == EXIT_OK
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
        seen = _stub_engine(monkeypatch)
        assert execute(run, _args(fresh=True)) == EXIT_OK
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
        seen = _stub_engine(monkeypatch)
        assert execute(run, _args(fresh=True)) == EXIT_OK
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
        _stub_engine(monkeypatch)
        run = _run(path)
        assert execute(run, _args()) == EXIT_OK
        plan_file = run.run_dir / "harnesses.json"
        edited = json.loads(plan_file.read_text())
        edited["steps"]["s"]["harness"] = "nosuchcli:ghost/model"
        plan_file.write_text(json.dumps(edited))
        seen = _stub_engine(monkeypatch)
        assert execute(run, _args(fresh=True)) == EXIT_OK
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
        _stub_engine(monkeypatch)
        run = _run(path)
        assert execute(run, _args()) == EXIT_OK
        seen = _stub_engine(monkeypatch)
        assert execute(run, _args(fresh=True)) == EXIT_OK
        fresh = json.loads((run.run_dir / "harnesses.json").read_text())
        # Run one accepted A, so the rotation counter moved to 1 and the fresh
        # decision lands on B — proof the map was re-decided, not kept.
        assert fresh["steps"]["s"]["harness"] == HARNESS_B
        assert seen == [HARNESS_B]
