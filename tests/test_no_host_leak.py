# Copyright 2026 Agent Memoir Developers (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The public repository must contain nothing from a host's private tree.

glide is developed alongside a private host project, and this repository is
world-readable and permanent. Every commit is a publication, so a leak is not a
bug to fix later — it is already out.

The rules this file enforces come from the repository's own ``AGENTS.md``:

* no host paths, and no path that only exists on the host machine or its server;
* no host identifiers, phase numbers, or phase files;
* no run state — ledgers, run directories, rotation files, journals, pending
  commits, logs;
* no secrets, in any form, anywhere;
* no host policy in code: phase selection, publication, GitHub automation,
  reservation boards.

The scan runs as a test rather than only as a pre-commit step, because a gate
nobody runs is not a gate. ``make leakscan`` runs the same patterns over the files
git knows about; this runs them over the working tree.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

# The repository root, from this file: tests/ -> the root.
ROOT = Path(__file__).resolve().parents[1]

# Directories that are not ours to scan. `private/` holds a verbatim copy of the
# host tree and is git-ignored on purpose; `.venv` is installed dependencies.
SKIP_DIRS = {
    ".git",
    ".venv",
    "private",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "dist",
    "build",
}

# Files whose *name* is matched by the scan but whose content legitimately
# contains a pattern, because the file exists to describe the rule. Skipping them
# would be cheating if the rule were not also asserted below; it is, twice.
ALLOWLIST = {
    Path("AGENTS.md"),
    Path("Makefile"),
    Path("tests/test_no_host_leak.py"),
}

# A host path segment, or a nested private tree.
HOST_PATH = re.compile(r"private/clio-private|clio-private")

# A phase number, or a phase file. Six digits after `phase-`.
PHASE = re.compile(r"phase-\d{6}")

# A credential assignment.
#
# The right-hand side must be a *literal*: a quoted string, or a bare opaque value
# that ends there. That discriminator is what keeps the scan honest.
# `token = match.group(1)` is a signal token, not a credential, and a scan that
# flagged it would be a scan people learn to skip -- which is how a real credential
# gets committed. A call, or a dotted attribute, is therefore excluded.
#
# The value need not look like a secret: a bare `password = "changeme"` is already
# a finding, because it means a credential is being written down.
#
# The leading `\b` is what keeps `HARNESS_TOKEN = "harness"` out of the results:
# a signal-token constant is not a credential, and an underscore is a word
# character, so there is no boundary before the `TOKEN` inside the name.
SECRET = re.compile(
    r"\b(api[_-]?key|token|secret|password|passwd|credential)"
    r"\s*[:=]\s*(?:"
    r"[\"'][^\"'\s]{6,}[\"']"
    r"|[A-Za-z0-9_-]{8,}(?![A-Za-z0-9_.-])"
    r")",
    re.IGNORECASE,
)

# Run-state artefacts. A file with one of these names is run state, and run state
# is never committed.
RUN_STATE_NAMES = (
    "ledger.json",
    "resume.json",
    "run.json",
    "publication.json",
    "harnesses.json",
    ".pending-commit.json",
    "state.json",
    "driver.log",
    "reminders.log",
)
RUN_STATE = re.compile(
    r"\.harness-rotation-|\.glide-rotation-|coordination/state\.json"
)

# Host policy that must never appear in engine code. These are the words a
# ported-in behaviour would carry.
HOST_POLICY = re.compile(
    r"\b(reservation_id|reservation_store|reserve_phase|phase_reservations"
    r"|takeover|next_phase|publish_phase|roadmap|phase_number)\b"
)

# The stage-path rule, which is the engine's one hard layout constraint.
LAYOUT = re.compile(r"(pipelines|stages|workers)/[A-Za-z0-9_.-]+\.md")


def tracked_files() -> list[Path]:
    """Return every scannable file in the working tree.

    Returns:
        Absolute paths, with the skip directories and the allowlist removed.
    """
    found: list[Path] = []
    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(ROOT)
        if set(relative.parts) & SKIP_DIRS:
            continue
        if relative in ALLOWLIST:
            continue
        found.append(path)
    return found


def rel(path: Path) -> str:
    """Return a path relative to the repository root, for a failure message.

    Args:
        path: The absolute path.

    Returns:
        The relative path as a string.
    """
    return str(path.relative_to(ROOT))


class TestNoHostContent:
    """Nothing from a host's private tree may appear here."""

    def test_the_scanner_actually_reads_files(self) -> None:
        """A scan that matched nothing because it read nothing would pass forever.

        Without this, a broken glob would make every other test in this file
        vacuously true.
        """
        files = tracked_files()
        assert len(files) > 20
        assert any(rel(path).endswith(".py") for path in files)
        assert any(rel(path).endswith(".md") for path in files)

    def test_no_host_path(self) -> None:
        """No host path, and no path that only exists on the host machine."""
        hits = [
            f"{rel(path)}: {line.strip()}"
            for path in tracked_files()
            for line in _lines(path)
            if HOST_PATH.search(line)
        ]
        assert not hits, "host path found:\n" + "\n".join(hits[:10])

    def test_no_phase_number(self) -> None:
        """A phase number identifies a unit of a host's private work."""
        hits = [
            f"{rel(path)}: {line.strip()}"
            for path in tracked_files()
            for line in _lines(path)
            if PHASE.search(line)
        ]
        assert not hits, "phase number found:\n" + "\n".join(hits[:10])

    def test_no_credential_assignment(self) -> None:
        """A bare ``token =`` is already a finding.

        The value is not required to look like a secret, because a placeholder in
        a fixture is exactly how one gets committed by accident.
        """
        hits = [
            f"{rel(path)}: {line.strip()}"
            for path in tracked_files()
            for line in _lines(path)
            if SECRET.search(line)
        ]
        assert not hits, "credential assignment found:\n" + "\n".join(hits[:10])

    def test_no_run_state(self) -> None:
        """Ledgers, journals, and rotation files are run state, never committed."""
        offenders = [
            rel(path)
            for path in tracked_files()
            if path.name in RUN_STATE_NAMES or RUN_STATE.search(rel(path))
        ]
        assert not offenders, f"run state committed: {offenders}"

    def test_no_run_state_directory(self) -> None:
        """A whole run directory is state too, whatever it is called."""
        offenders = [
            rel(path)
            for path in tracked_files()
            if "runs" in path.relative_to(ROOT).parts
        ]
        assert not offenders, f"run directory committed: {offenders}"

    def test_no_absolute_host_paths(self) -> None:
        """No path under the host user's home may be committed.

        A machine-specific absolute path is a leak even when it names nothing
        sensitive: it tells a reader where the author's files live, and it breaks
        on every other machine.
        """
        home = re.compile(r"/Users/[A-Za-z0-9._-]+/|/home/[A-Za-z0-9._-]+/")
        hits = [
            f"{rel(path)}: {line.strip()}"
            for path in tracked_files()
            for line in _lines(path)
            if home.search(line)
        ]
        assert not hits, "absolute home path found:\n" + "\n".join(hits[:10])


class TestNoHostPolicyInCode:
    """Host policy belongs in hooks, never in the engine."""

    def test_engine_sources_carry_no_host_policy(self) -> None:
        """The engine's own modules must not have grown a host behaviour.

        Source: AGENTS.md, "Host policy in code. Phase selection, publication and
        sync, GitHub automation, reservation boards, phase-file checks, parked-phase
        floors. These enter through hooks, never as engine behavior."
        """
        hits = [
            f"{rel(path)}: {line.strip()}"
            for path in (ROOT / "src" / "glide").rglob("*.py")
            for line in _lines(path)
            if HOST_POLICY.search(line)
        ]
        assert not hits, "host policy in engine code:\n" + "\n".join(hits[:10])

    def test_the_engine_does_not_import_a_git_helper(self) -> None:
        """Publication and sync live behind a host hook, not in the engine."""
        hits = [
            f"{rel(path)}: {line.strip()}"
            for path in (ROOT / "src" / "glide").rglob("*.py")
            for line in _lines(path)
            if re.search(
                r"^\s*(import|from)\s+\S*(gitsync|phase_reservations|next_phase)", line
            )
        ]
        assert not hits, f"engine imports a host helper: {hits}"

    def test_no_directory_name_is_required_by_the_engine(self) -> None:
        """A hardcoded layout name in engine code would break the one constraint
        that makes the engine layout-agnostic.

        Source: glide.md, "No engine code, check, or test may hardcode a directory
        name. A check takes the path it needs as input and derives the rest from the
        pipeline."
        """
        hits = [
            f"{rel(path)}: {line.strip()}"
            for path in (ROOT / "src" / "glide").rglob("*.py")
            for line in _lines(path)
            if LAYOUT.search(line)
        ]
        assert not hits, "engine hardcodes a layout path:\n" + "\n".join(hits[:10])

    @pytest.mark.parametrize("name", sorted(str(p) for p in ALLOWLIST))
    def test_each_allowlisted_file_declares_the_rule(self, name: str) -> None:
        """Allowlisting a file must not allowlist a rule going missing.

        Each allowlisted file exists to *describe* a pattern, so it has to still
        describe it. If one stopped, the scan above would be scanning for
        something nobody had written down.
        """
        text = (ROOT / name).read_text()
        for marker in ("clio-private", "phase-", "token", "secret", "password"):
            assert marker in text, f"{name} no longer declares {marker!r}"


def _lines(path: Path) -> list[str]:
    """Return a file's lines, skipping any that cannot be decoded.

    Args:
        path: The file to read.

    Returns:
        Its text lines. Binary files yield nothing, which is correct: a compiled
        artefact is not a leak, and a missing one is a different problem.
    """
    try:
        return path.read_text(errors="strict").splitlines()
    except (UnicodeDecodeError, OSError):
        return []


@pytest.mark.parametrize(
    ("pattern", "sample"),
    [
        (HOST_PATH, "see private/clio-private/harness/runner.py"),
        (PHASE, "the file phase-100606-parallel-write.md"),
        (SECRET, 'API_KEY = "abcdef123456"'),
        (SECRET, "password: hunter2hunter2"),
        (HOST_POLICY, "reservation_id = 'rsv-1'"),
        (RUN_STATE, "wrote .harness-rotation-default-ab12cd34.json"),
    ],
)
def test_each_pattern_actually_matches(pattern: re.Pattern[str], sample: str) -> None:
    """A pattern that stopped matching would make its own test vacuous.

    This is the mirror of the "scanner reads files" test: it proves the patterns
    are live, so a green scan means "no leaks" rather than "no rules".
    """
    assert pattern.search(sample), f"{pattern.pattern} no longer matches {sample!r}"


@pytest.mark.parametrize(
    "sample",
    [
        "an ordinary sentence about phases and tokens",
        "phase-12345 is too short to be a phase number",
        "see docs/pipeline-format.md for the format",
        "rotation is stored beside the run",
        "api_key_here_is_a_name_not_a_value",
        "token = match.group(1)",
        "self.token_secret_cache = compute()",
    ],
)
def test_the_patterns_do_not_overreach(sample: str) -> None:
    """A leak scan that cries wolf is a leak scan people learn to skip.

    Each sample is something an honest sentence about this engine could say. None
    may match.
    """
    assert not HOST_PATH.search(sample)
    assert not PHASE.search(sample)
    assert not SECRET.search(sample)
    assert not HOST_POLICY.search(sample)
    assert not RUN_STATE.search(sample)
