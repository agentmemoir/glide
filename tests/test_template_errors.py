# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A template that formats badly stops as a failure, whatever the input's type.

Source: ``glide/pipeline.py`` (``format_run_dir``), ``glide/run.py`` (``_derive_run_id``),
``glide/render.py`` (a string binding). Indexing or attribute access on a typed
input raises ``TypeError`` or ``AttributeError``, which the formatters did not catch.
"""

from __future__ import annotations

from typing import Any

import pytest

from builders import stub_invoke
from glide.errors import Fail
from glide.pipeline import load
from glide.router import drive
from steps import one_step
from test_authority import build_run

BAD_TEMPLATES = ["{run_number[0]}", "{run_number.nope}"]


@pytest.mark.parametrize("template", BAD_TEMPLATES)
def test_run_dir_template_that_formats_badly_is_a_fail(
    build: Any, template: str
) -> None:
    """A typed input indexed or dotted in a run_dir template is a config failure."""
    path = build({"s": one_step()}, run_dir=f"runs/{template}")
    with pytest.raises(Fail, match="run_dir template"):
        load(path).format_run_dir({"run_number": 1})


@pytest.mark.parametrize("template", BAD_TEMPLATES)
def test_run_id_template_that_formats_badly_is_a_fail(
    build: Any, tmp_path: Any, template: str
) -> None:
    """A run_id template that cannot format stops before the run starts."""
    with pytest.raises(Fail, match="run_id template"):
        build_run(build, {"s": one_step()}, tmp_path, extra=f"run_id: '{template}'\n")


@pytest.mark.parametrize("template", BAD_TEMPLATES)
def test_binding_that_formats_badly_is_a_fail(
    build: Any, tmp_path: Any, template: str
) -> None:
    """A string binding that cannot format stops the step, not the process."""
    run = build_run(build, {"s": one_step(bindings={"X": template})}, tmp_path)
    with pytest.raises(Fail, match="formats badly"):
        drive(run, run.pipe, stub_invoke())
