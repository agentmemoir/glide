# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Shared fixtures.

Three rules make the whole suite hermetic, and all are enforced here rather than
remembered per test:

* **A fake PATH with stub CLIs.** Any test that exercises harness availability
  points PATH at a temp directory of stub executables *and* points HOME at the same
  temp root. The engine prepends its own install directories to PATH before every
  availability check, so without a fake HOME a "hermetic" test would still reach
  the developer's real CLIs.
* **A pipeline builder, not hand-written YAML.** Every test declares its steps and
  bindings through one helper, so a test file never has to keep a valid pipeline in
  sync with the format by hand.
* **Temporary storage the host will execute.** Hook and stub tests run real shell
  scripts out of ``tmp_path``, so pytest's base temp directory is pointed at a
  directory :mod:`exec_tempdir` proved executable, rather than assuming the
  default temporary directory runs files. ``GLIDE_PYTEST_TMP_ROOT`` names one
  instead, and skips the probe.

The text those helpers generate lives in ``tests/builders.py``; this module is only
the fixtures and the constants.
"""

from __future__ import annotations

import os
import shutil
import stat
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from builders import (
    BINARIES,
    HARNESS_A,
    HARNESS_B,
    HARNESS_C,
    NAMES,
    ledger_of,
    make_stub_bin,
    pipeline_yaml,
    read_json,
    resume_of,
    stage_text,
    stub_invoke,
    write_stage,
)
from exec_tempdir import make_exec_dir
from glide.pipeline import load
from glide.run import Run

#: The environment variable that names the temporary root pytest must use. When
#: it is set, the probe is skipped and this directory is the temp root.
TMP_ROOT_ENV = "GLIDE_PYTEST_TMP_ROOT"


def _invoke(seen: list[str]) -> Any:
    """Build an invoke stub that records each harness it ran, then signals."""
    base = stub_invoke({"s": "S_DONE"})

    def invoke(harness: str, *args: Any, **kwargs: Any) -> tuple[str, dict[str, Any]]:
        seen.append(harness)
        return base(harness, *args, **kwargs)

    return invoke


def run_for(path: Path) -> Run:
    """Return a run over the built pipeline, with its own run directory."""
    pipe = load(path)
    root = path.parent
    run_dir = root / "rd"
    run_dir.mkdir(exist_ok=True)
    return Run(pipe, root, {"run_number": 1}, run_dir, root, "rk")


def run_args(**overrides: Any) -> SimpleNamespace:
    """Return the CLI arguments one execute tick reads."""
    return SimpleNamespace(
        fresh=overrides.pop("fresh", False), customize_harness=False, **overrides
    )


def stub_engine(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Stub the PATH lookup and the harness invocation, and return the recorder."""

    def stub_lookup(name: str) -> str:
        """Report every stub binary as installed."""
        return f"/stub/{name}"

    monkeypatch.setattr("glide.runner_app._lookup", lambda: stub_lookup)
    seen: list[str] = []
    monkeypatch.setattr("glide.invoke.invoke", _invoke(seen))
    return seen


def pytest_configure(config: pytest.Config) -> None:
    """Point pytest's base temp directory at storage this host will execute.

    The hook tests run real shell scripts out of ``tmp_path``, and several suites
    put a stub CLI on PATH, so ``tmp_path`` has to be on a filesystem that can
    execute. A host may mount its temporary storage ``noexec``, and then every
    such test fails on a permission error that has nothing to do with the code.
    Rather than assume the default temp directory runs files, probe for one that
    does and use it. When none can, pytest's own default is left in place and the
    failure is visible, instead of hidden behind a location that happens to work
    on this host.

    ``GLIDE_PYTEST_TMP_ROOT`` overrides the probe. It names the temp root to
    use, and the probe is then skipped, so a run can be pinned to a directory
    whose filesystem is known in advance. This is how CI runs the suite with its
    temp root on a ``noexec`` mount. Unset, the behaviour is the probe alone.
    """
    named = os.environ.get(TMP_ROOT_ENV)
    if named:
        Path(named).mkdir(parents=True, exist_ok=True)
        config.option.basetemp = named
        return
    executable = make_exec_dir()
    if executable:
        config.option.basetemp = executable


__all__ = [
    "BINARIES",
    "HARNESS_A",
    "HARNESS_B",
    "HARNESS_C",
    "NAMES",
    "all_installed",
    "build",
    "fake_path",
    "hook_script",
    "hooks_dir",
    "ledger_of",
    "make_stub_bin",
    "only_agy",
    "pipeline_yaml",
    "read_json",
    "resume_of",
    "run_dir",
    "stage_text",
    "stub_invoke",
    "write_stage",
]


@pytest.fixture
def exec_dir() -> Iterator[Path]:
    """Yield a directory this host runs files from, for a stub that must run.

    ``tmp_path`` is not one when ``GLIDE_PYTEST_TMP_ROOT`` names a ``noexec`` root.
    """
    directory = make_exec_dir()
    assert directory, "this host has no directory that permits execution"
    yield Path(directory)
    shutil.rmtree(directory, ignore_errors=True)


@pytest.fixture
def fake_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[..., Path]:
    """Return a helper that points PATH and HOME at a temp directory.

    HOME moves too because the engine prepends ``~/.local/bin`` and
    ``~/.opencode/bin`` to PATH before every availability check. Without a fake
    HOME, a test that "proves" a CLI is absent would still find the developer's
    real one.

    Args:
        tmp_path: The per-test temp directory.
        monkeypatch: pytest's monkeypatch fixture.

    Returns:
        A callable taking the executable names to make available.
    """
    root = tmp_path / "fakehome"
    root.mkdir()
    monkeypatch.setenv("HOME", str(root))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(root / ".config"))

    def install(*names: str) -> Path:
        """Point PATH at a stub directory holding the named executables.

        Args:
            *names: The executables to make available.

        Returns:
            The stub directory.
        """
        binaries = make_stub_bin(root / "bin", names)
        monkeypatch.setenv("PATH", f"{binaries}:/usr/bin:/bin")
        return binaries

    return install


@pytest.fixture
def only_agy(fake_path: Callable[..., Path]) -> Path:
    """Install only the ``agy`` stub, so a missing head can be observed.

    Args:
        fake_path: The fake-PATH helper.

    Returns:
        The stub directory.
    """
    return fake_path("agy")


@pytest.fixture
def all_installed(fake_path: Callable[..., Path]) -> Path:
    """Install every stub binary the fixture harnesses need.

    Args:
        fake_path: The fake-PATH helper.

    Returns:
        The stub directory.
    """
    return fake_path(*sorted(set(BINARIES.values())))


@pytest.fixture
def build(tmp_path: Path) -> Callable[..., Path]:
    """Return a helper that writes a pipeline and its stages into a temp tree.

    Args:
        tmp_path: The per-test temp directory.

    Returns:
        A callable taking a step mapping and returning the pipeline file path.
    """

    def make(steps: dict[str, Any], **kwargs: Any) -> Path:
        """Write the pipeline and a default stage per step that needs one.

        Args:
            steps: Step id to its definition. A step without a ``stage`` key gets
                a generated stage declaring exactly the placeholders it binds. The
                mapping is copied, so one step definition may be reused across
                several pipelines.
            **kwargs: Forwarded to :func:`pipeline_yaml`.

        Returns:
            The pipeline file path.
        """
        root = tmp_path / "wf"
        (root / "stages").mkdir(parents=True, exist_ok=True)
        steps = {sid: dict(step) for sid, step in steps.items()}
        for sid, step in steps.items():
            if "stage" in step:
                continue
            step["stage"] = f"stages/{sid}.md"
            write_stage(
                root / "stages",
                f"{sid}.md",
                name=f"stage_{sid.replace('-', '_')}",
                placeholders=sorted(step.get("bindings", {})),
            )
        path = root / "pipeline.yaml"
        path.write_text(pipeline_yaml(steps, **kwargs))
        return path

    return make


@pytest.fixture
def hooks_dir(tmp_path: Path) -> Path:
    """Return a directory for hook scripts.

    The hooks a test runs are real shell scripts, not stubs: the boundary under
    test is the exit code, and faking that would test the fake.

    Args:
        tmp_path: The per-test temp directory.

    Returns:
        The directory, created.
    """
    path = tmp_path / "hooks"
    path.mkdir()
    return path


def hook_script(path: Path, body: str) -> Path:
    """Write an executable shell script.

    Args:
        path: Where to write it.
        body: The script body, without the shebang.

    Returns:
        The written path, made executable.
    """
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return path


@pytest.fixture
def run_dir(tmp_path: Path) -> Path:
    """Return an empty run directory for a test.

    Args:
        tmp_path: The per-test temp directory.

    Returns:
        The run directory, created.
    """
    path = tmp_path / "rd"
    path.mkdir()
    return path
