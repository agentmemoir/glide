# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Tests must use probed temporary storage, never their own.

``conftest.pytest_configure`` points pytest's base temp directory at a directory
:mod:`exec_tempdir` proved executable, so every ``tmp_path`` a test writes an
executable into can actually run it. A test that makes its own temporary
directory with ``tempfile.mkdtemp`` or ``tempfile.TemporaryDirectory``, or names
the system temp path directly, opts out of that proof: on a host that mounts
temporary storage ``noexec`` its stub cannot run, and the failure names a
permission that is in fact correct. This scan keeps a new test from reintroducing
the bypass. It runs as ``make noexecscan``.
"""

from __future__ import annotations

import re
from pathlib import Path

TESTS = Path(__file__).resolve().parent

# The helper is the one place allowed to create and probe a directory. This
# scanner names the banned patterns, so it is excluded from its own scan.
SKIP = {TESTS / "exec_tempdir.py", Path(__file__).resolve()}

BYPASS_CALLS = ("tempfile.mkdtemp(", "tempfile.TemporaryDirectory(")
SYSTEM_TEMP = re.compile(r"""["']/tmp(?:/|["'])""")


def _offenders() -> list[str]:
    """Return one ``file:line: pattern`` line per banned occurrence."""
    found: list[str] = []
    for path in sorted(TESTS.rglob("*.py")):
        if path in SKIP:
            continue
        text = path.read_text(encoding="utf-8")
        for number, line in enumerate(text.splitlines(), 1):
            hits = [call for call in BYPASS_CALLS if call in line]
            if SYSTEM_TEMP.search(line):
                hits.append("hardcoded system temp")
            found.extend(f"{path.relative_to(TESTS)}:{number}: {hit}" for hit in hits)
    return found


def test_tests_use_only_probed_temporary_storage() -> None:
    """No test creates its own temporary directory or names the system temp."""
    offenders = _offenders()
    assert not offenders, (
        "use pytest's tmp_path, which exec_tempdir probes, not mkdtemp, "
        "TemporaryDirectory, or a hardcoded system temp:\n" + "\n".join(offenders)
    )
