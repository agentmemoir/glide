# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The log functions of the audit playbook read a CI log that names no step.

Source: `docs/auditing-glide-defensive.md` section 4.3 and
`.github/workflows/ci.yml`. Issue #317: `gh` labelled every line `UNKNOWN STEP`,
so `suite` and `skipped` printed nothing.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def _log(job: str, command: str, *lines: str) -> str:
    """Return the log lines of one command, as `gh run view --log` prints them."""
    texts = [f"##[group]Run {command}", "##[endgroup]", *lines]
    return "".join(f"{job}\tUNKNOWN STEP\t2026-01-01T00:00:00Z {t}\n" for t in texts)


def test_skipped_tests_are_read_from_the_test_step_only(tmp_path: Path) -> None:
    """Other steps and the `noexec` job run tests too, and are left out."""
    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text())
    steps = workflow["jobs"]["verify"]["steps"]
    [test] = [step["run"] for step in steps if step.get("name") == "Test suite"]
    skip = "SKIPPED [1] tests/test_a.py:1: absent"
    log = "".join(
        _log(f"verify (py {version})", test, skip)
        + _log(f"verify (py {version})", "make leakscan", "SKIPPED [1] other step")
        for version in ("3.11", "3.12")
    )
    log += _log("noexec temp root", test, "SKIPPED [1] other job")
    (tmp_path / "R1.log").write_text(log)
    page = (ROOT / "docs" / "auditing-glide-defensive.md").read_text()
    blocks = re.findall(r"^```bash\n(.*?)^```$", page, re.M | re.S)
    [functions] = [block for block in blocks if "\nsuite()" in block]

    done = subprocess.run(
        ["bash", "-c", f"{functions}skipped"],
        env={**os.environ, "REPORT_DIR": str(tmp_path)},
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )

    assert [line.split(maxsplit=1) for line in done.stdout.splitlines()] == [
        ["2", skip]
    ]
