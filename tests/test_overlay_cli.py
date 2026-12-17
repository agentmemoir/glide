# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The pipeline commands resolve overlays before planning or diagnostics."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from builders import HARNESS_A, HARNESS_B
from glide.cli import build_parser, build_run, main
from glide.pipeline import load
from glide.plan import plan_harnesses, save_plan
from glide.selftest import check_binaries, check_models, doctor, run_selftest
from steps import one_step

LOCAL = "opencode:local/model@high"


def _missing_binary(_binary: str) -> None:
    return None


def test_dry_run_names_sibling_overlay_and_effective_model(
    build: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: Any,
) -> None:
    """A preview reports its local source without writing the run directory."""

    def lookup(name: str) -> str | None:
        return "/stub/opencode" if name == "opencode" else None

    monkeypatch.setattr(
        "glide.harness.registry.default_lookup",
        lookup,
    )
    pipe = build({"s": one_step()}, inputs={"run_number": 1})
    overlay = pipe.with_name(".pipeline.jsonc")
    overlay.write_text(
        json.dumps({"stages": {"s": [LOCAL]}, "names": {LOCAL: "Local Model"}})
    )
    assert (
        main(["run", "--pipeline", str(pipe), "--repo", str(tmp_path), "--dry-run"])
        == 0
    )
    streams = capsys.readouterr()
    payload = json.loads(streams.out)
    assert payload["steps"][0]["planned"] == LOCAL
    assert payload["steps"][0]["display"] == "Local Model"
    assert f"harness overlay: {overlay}" in streams.err
    assert not (tmp_path / "run").exists()


@pytest.mark.parametrize("command", ["run", "selftest", "doctor"])
def test_shared_explicit_overlay_takes_precedence(
    build: Any,
    tmp_path: Path,
    command: str,
) -> None:
    """All pipeline commands accept the same override flag."""
    pipe = build({"s": one_step()}, inputs={"run_number": 1})
    pipe.with_name(".pipeline.json").write_text("invalid sibling")
    explicit = tmp_path / "chosen.jsonc"
    explicit.write_text(json.dumps({"stages": {"s": [LOCAL]}}))
    args = build_parser().parse_args(
        [
            command,
            "--pipeline",
            str(pipe),
            "--repo",
            str(tmp_path),
            "--harness-overlay",
            str(explicit),
        ]
    )
    run = build_run(args)
    assert run is not None
    assert run.harnesses("s") == [LOCAL]
    assert run.overlay_path == explicit
    assert run.overlay_source == "explicit"


@pytest.mark.parametrize("command", ["run", "selftest", "doctor"])
def test_explicit_missing_overlay_is_config_error(
    build: Any,
    tmp_path: Path,
    command: str,
    capsys: Any,
) -> None:
    """An explicit typo cannot silently use the committed model."""
    pipe = build({"s": one_step()}, inputs={"run_number": 1})
    missing = tmp_path / "missing.json"
    assert (
        main(
            [
                command,
                "--pipeline",
                str(pipe),
                "--repo",
                str(tmp_path),
                "--harness-overlay",
                str(missing),
            ]
        )
        == 2
    )
    streams = capsys.readouterr()
    payload = json.loads(streams.out)
    assert str(missing) in json.dumps(payload)
    assert not (tmp_path / "run").exists()


@pytest.mark.parametrize("command", ["run", "selftest", "doctor"])
def test_invalid_sibling_stops_pipeline_command(
    build: Any,
    tmp_path: Path,
    command: str,
    capsys: Any,
) -> None:
    """Diagnostics and execution share the same fail-closed loader."""
    pipe = build({"s": one_step()}, inputs={"run_number": 1})
    overlay = pipe.with_name(".pipeline.json")
    overlay.write_text('{"stages": {"typo": ["opencode:local/model"]}}')
    assert main([command, "--pipeline", str(pipe), "--repo", str(tmp_path)]) == 2
    assert str(overlay) in capsys.readouterr().out


def test_doctor_reports_only_effective_ids_and_overlay_source(
    build: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: Any,
) -> None:
    """An explicit overlay changes the actual doctor command's report."""
    monkeypatch.setattr("glide.selftest.harness_lookup", _missing_binary)
    pipe = build({"s": one_step()}, inputs={"run_number": 1})
    overlay = tmp_path / "chosen.json"
    overlay.write_text(
        json.dumps({"stages": {"s": [LOCAL]}, "names": {LOCAL: "Local Model"}})
    )
    assert (
        main(["doctor", "--pipeline", str(pipe), "--harness-overlay", str(overlay)])
        == 2
    )
    report = json.loads(capsys.readouterr().out)
    assert report["harnesses"] == [
        {
            "harness": LOCAL,
            "display": "Local Model",
            "binary": "opencode",
            "installed": False,
            "path": None,
        }
    ]
    assert report["harness_overlay"] == {"path": str(overlay), "source": "explicit"}


def test_selftest_reports_effective_ids_and_sibling_source(
    build: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: Any,
) -> None:
    """The model catalog and binary checks see the same replacement list."""
    monkeypatch.setattr("glide.selftest.harness_lookup", _missing_binary)
    pipe = build({"s": one_step()}, inputs={"run_number": 1})
    overlay = pipe.with_name(".pipeline.json")
    overlay.write_text(json.dumps({"stages": {"s": [LOCAL]}}))
    args = build_parser().parse_args(
        ["selftest", "--pipeline", str(pipe), "--repo", str(tmp_path)]
    )
    run = build_run(args)
    assert run is not None
    assert [item["check"] for item in check_binaries(run)] == [f"{LOCAL} binary"]
    assert [item["check"] for item in check_models(run)] == [f"{LOCAL} model listed"]
    assert main(["selftest", "--pipeline", str(pipe), "--repo", str(tmp_path)]) == 2
    report = json.loads(capsys.readouterr().out)
    names = [item["check"] for item in report["checks"]]
    assert f"{LOCAL} binary" in names
    assert f"{HARNESS_A} binary" not in names
    assert report["harness_overlay"] == {"path": str(overlay), "source": "sibling"}


@pytest.mark.parametrize(("cli", "share"), [("opencode", True), ("cmd", False)])
def test_selftest_shares_model_presence_only_for_catalog_checks(
    build: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    cli: str,
    share: bool,
) -> None:
    high = f"{cli}:go/deepseek-v4.1-flash@high"
    maximum = f"{cli}:go/deepseek-v4.1-flash@max"
    pipe = build({"s": one_step()}, inputs={"run_number": 1})
    args = ["selftest", "--pipeline", str(pipe), "--repo", str(tmp_path)]
    run = build_run(build_parser().parse_args(args))
    assert run is not None
    checked: list[str] = []

    def model_check(harness: str) -> dict[str, Any]:
        checked.append(harness)
        return {"ok": harness == maximum, "detail": harness}

    monkeypatch.setattr("glide.selftest._model_check", model_check)
    results = check_models(run, {"s": [high, maximum]})
    assert checked == [high, maximum]
    assert [result["ok"] for result in results] == [share, True]


@pytest.mark.parametrize("replace_overlay", [True, False], ids=["changed", "removed"])
def test_selftest_checks_saved_overlay_options(
    build: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: Any,
    replace_overlay: bool,
) -> None:
    """A bound selftest checks the same saved choices that resume will keep."""

    def lookup(binary: str) -> str | None:
        return "/stub/agy" if binary == "agy" else None

    def saved_lookup(binary: str) -> str:
        return f"/stub/{binary}"

    def model_check(harness: str) -> dict[str, Any]:
        model_checks.append(harness)
        return {"check": harness, "ok": True, "detail": "listed"}

    def probe(harnesses: list[str]) -> list[dict[str, Any]]:
        live_probes.append(harnesses)
        return []

    monkeypatch.setattr(
        "glide.selftest.harness_lookup",
        lookup,
    )
    model_checks: list[str] = []
    live_probes: list[list[str]] = []
    monkeypatch.setattr(
        "glide.selftest._model_check",
        model_check,
    )
    monkeypatch.setattr(
        "glide.liveprobe.probe_all",
        probe,
    )
    pipe = build({"s": one_step()}, inputs={"run_number": 1})
    overlay = pipe.with_name(".pipeline.json")
    overlay.write_text(json.dumps({"stages": {"s": [HARNESS_B]}}))
    args = build_parser().parse_args(
        ["selftest", "--pipeline", str(pipe), "--repo", str(tmp_path)]
    )
    initial_run = build_run(args)
    assert initial_run is not None
    saved_plan, _ = plan_harnesses(initial_run, lookup=saved_lookup)
    save_plan(initial_run.run_dir, saved_plan)

    if replace_overlay:
        overlay.write_text(json.dumps({"stages": {"s": [LOCAL]}}))
    else:
        overlay.unlink()
    bound_run = build_run(args)
    assert bound_run is not None
    assert run_selftest(bound_run, live=True) == 0

    report = json.loads(capsys.readouterr().out)
    names = [item["check"] for item in report["checks"]]
    assert names.count(f"{HARNESS_B} binary") == 1
    assert f"{LOCAL} binary" not in names
    assert model_checks == [HARNESS_B]
    assert live_probes == [[HARNESS_B]]
    assert report["harness_overlay"] == {"source": "saved plan"}


def test_selftest_reports_a_saved_harness_only_edit(
    build: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: Any,
) -> None:
    """A harness-only edit in the saved plan is reported, not failed as config."""

    def which(binary: str) -> str | None:
        return "/stub/opencode" if binary == "opencode" else "/stub/agy"

    def model_check(harness: str) -> dict[str, Any]:
        model_checks.append(harness)
        return {"check": harness, "ok": True, "detail": "listed"}

    monkeypatch.setattr("glide.selftest.harness_lookup", which)
    monkeypatch.setattr("glide.selftest._model_check", model_check)
    model_checks: list[str] = []
    pipe = build({"s": one_step()}, inputs={"run_number": 1})
    overlay = pipe.with_name(".pipeline.json")
    overlay.write_text(json.dumps({"stages": {"s": [HARNESS_B]}}))
    args = build_parser().parse_args(
        ["selftest", "--pipeline", str(pipe), "--repo", str(tmp_path)]
    )
    initial_run = build_run(args)
    assert initial_run is not None
    saved_plan, _ = plan_harnesses(initial_run, lookup=lambda binary: f"/stub/{binary}")
    save_plan(initial_run.run_dir, saved_plan)
    # The operator edits only the harness id; no index or display edit.
    plan_file = initial_run.run_dir / "harnesses.json"
    edited = json.loads(plan_file.read_text())
    edited["steps"]["s"]["harness"] = LOCAL
    plan_file.write_text(json.dumps(edited))

    bound_run = build_run(args)
    assert bound_run is not None
    assert run_selftest(bound_run) == 0

    report = json.loads(capsys.readouterr().out)
    names = [item["check"] for item in report["checks"]]
    # The saved option list keeps the old alternative and gains the edited id:
    # both are reported, and neither fails the command.
    assert f"{LOCAL} binary" in names
    assert f"{HARNESS_B} binary" in names
    assert model_checks == [HARNESS_B, LOCAL]
    assert report["harness_overlay"] == {"source": "saved plan"}


def test_doctor_without_overlay_has_original_payload(
    build: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An absent sibling adds no report keys or display changes."""
    monkeypatch.setattr("glide.selftest.harness_lookup", _missing_binary)
    path = build({"s": one_step()}, inputs={"run_number": 1})
    assert doctor(load(path)) == {
        "pipeline": str(path),
        "harnesses": [
            {
                "harness": HARNESS_A,
                "display": "Alpha One",
                "binary": "opencode",
                "installed": False,
                "path": None,
            }
        ],
        "all_installed": False,
    }
    assert not path.with_name(".pipeline.json").exists()
