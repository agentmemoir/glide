# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The pipeline commands resolve overlays before planning or diagnostics."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from builders import HARNESS_A
from glide.cli import build_parser, build_run, main
from glide.pipeline import load
from glide.selftest import check_binaries, check_models, doctor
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
        "glide.runner_app.default_lookup",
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
    monkeypatch.setattr("glide.selftest.shutil.which", _missing_binary)
    pipe = build({"s": one_step()}, inputs={"run_number": 1})
    overlay = tmp_path / "chosen.json"
    overlay.write_text(
        json.dumps({"stages": {"s": [LOCAL]}, "names": {LOCAL: "Local Model"}})
    )
    assert (
        main(["doctor", "--pipeline", str(pipe), "--harness-overlay", str(overlay)])
        == 0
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
    monkeypatch.setattr("glide.selftest.shutil.which", _missing_binary)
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


def test_doctor_without_overlay_has_original_payload(
    build: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An absent sibling adds no report keys or display changes."""
    monkeypatch.setattr("glide.selftest.shutil.which", _missing_binary)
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
