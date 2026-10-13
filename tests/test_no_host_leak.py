# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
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
nobody runs is not a gate. ``make leakscan`` runs the same suite. The file set
is what git would publish — tracked files plus untracked-but-not-ignored ones
— so machine-local files that git ignores can never fail the gate.
"""

from __future__ import annotations

import contextlib
import os
import re
import subprocess
from pathlib import Path

# The repository root, from this file: tests/ -> the root.
ROOT = Path(__file__).resolve().parents[1]

# Directories that are not ours to scan. `.venv` is installed dependencies. The
# cache directories are written by tools during a run, and `.pytest-tmp` is
# pytest's base temp directory, which the hook tests write real scripts into — so
# it necessarily holds this host's absolute paths and run state. It is covered by
# the same git-ignore rule as the other tool directories, so it is never
# published either.
SKIP_DIRS = {
    ".git",
    ".venv",
    "private",
    "__pycache__",
    ".pytest_cache",
    ".pytest-tmp",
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
    Path("tests/test_leak_patterns.py"),
}

# A nested private-checkout path. This is deliberately structural: spelling the
# host's own directory or project name inside a public scanner would itself
# leak the layout this test exists to protect, so the pattern matches the
# shape — `private/` followed by another path segment — and never a real name.
# The host checks its own literals from its own checkout, where they belong.
HOST_PATH = re.compile(r"(?<![A-Za-z0-9_.-])private/[A-Za-z0-9_.-]+")

# A path under another user's home directory. Defined here, beside HOST_PATH,
# because this file is the allowlisted home of the patterns: another file that
# needs one imports it rather than spelling a path the repository must not carry.
#
# The user segment is optional, so the pattern catches the home prefix itself and
# not only a path below it. A checker that borrowed this pattern would otherwise
# be narrower than the rule it stands for, and a bare `/Users/` in an example is
# the same leak as a full path: it tells a reader where the author's files live.
#
# The leading boundary keeps a `/home/` or `/Users/` that is part of a URL or a
# relative fragment (`example.com/home/docs`) from matching: only an absolute
# path, at the start of a line or after a separator, is the leak this looks for.
HOME_PATH = re.compile(
    r"(?<![A-Za-z0-9._-])/Users/[A-Za-z0-9._-]*"
    r"|(?<![A-Za-z0-9._-])/home/[A-Za-z0-9._-]*"
)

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
    """Return every file the scan may read.

    The set is what git would publish: tracked files plus untracked files that
    git does not ignore. A machine-local file git ignores — agent skills, tool
    caches — is invisible to the scan even when present, so the gate means the
    same thing on every machine. An uncommitted source file still scans, so a
    leak fails before it is ever committed.

    Returns:
        Absolute paths, with the skip directories and the allowlist removed.
    """
    try:
        completed = subprocess.run(
            ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
            cwd=ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return _walk_tree()
    found: list[Path] = []
    for raw in completed.stdout.split(b"\0"):
        if not raw:
            continue
        path = ROOT / os.fsdecode(raw)
        if not path.is_file():
            continue
        relative = path.relative_to(ROOT)
        if set(relative.parts) & SKIP_DIRS:
            continue
        if relative in ALLOWLIST:
            continue
        found.append(path)
    return found


def _walk_tree() -> list[Path]:
    """Fall back to the working tree when git is unavailable.

    This keeps the scan running outside a checkout, with the known weakness
    that git-ignored files are read too. Inside a checkout the git-backed set
    above always wins.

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
            for line in lines(path)
            if HOST_PATH.search(line)
        ]
        assert not hits, "host path found:\n" + "\n".join(hits[:10])

    def test_gitignored_skill_files_are_not_scanned(self) -> None:
        """Machine-local skills are git-ignored, so the scan must not read them.

        Source: issue #9. A SKILL.md under .agents/skills/ carries a private/
        path in its front matter. The scan answers what git would publish, so
        the file is invisible to it even when present. Only removes what this
        test created; a pre-existing skills tree is left alone.
        """
        probe = ROOT / ".agents" / "skills" / "probe" / "SKILL.md"
        probe.parent.mkdir(parents=True, exist_ok=True)
        try:
            probe.write_text("---\nfull-citations: private/research/probe.md\n---\n")
            assert probe not in tracked_files()
            hits = [
                line.strip()
                for path in tracked_files()
                for line in lines(path)
                if "private/research/probe" in line
            ]
            assert not hits, "ignored probe file scanned:\n" + "\n".join(hits[:5])
        finally:
            with contextlib.suppress(OSError):
                probe.unlink()
                probe.parent.rmdir()

    def test_no_phase_number(self) -> None:
        """A phase number identifies a unit of a host's private work."""
        hits = [
            f"{rel(path)}: {line.strip()}"
            for path in tracked_files()
            for line in lines(path)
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
            for line in lines(path)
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
        hits = [
            f"{rel(path)}: {line.strip()}"
            for path in tracked_files()
            for line in lines(path)
            if HOME_PATH.search(line)
        ]
        assert not hits, "absolute home path found:\n" + "\n".join(hits[:10])


def lines(path: Path) -> list[str]:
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
