# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""A temporary directory whose scripts this host will really run.

Several suites here stand in for a real command by writing an executable script
into a temporary directory and running it, or by putting that directory earlier
on PATH. Both only work when the filesystem holding the file permits execution.

Some hosts mount their temporary storage ``noexec``. There the file mode is
correct and the mount refuses, so nothing runs, and the failure is quiet in the
worst way: ``execvp`` treats a permission failure on one PATH entry as "keep
looking", so a real command answers instead of the stub, and a hook is reported
as a missing command when it exists and its mode is right.

``conftest.pytest_configure`` calls :func:`make_exec_dir` to point pytest's base
temp directory at a directory that was probed, so every ``tmp_path`` a test
writes an executable into can actually run it. The candidates are tried in order:

* the default temporary directory, which is what ``TMPDIR`` or the platform
  chooses;
* ``/dev/shm``, the other place a writable, normally-temporary directory lives;
* ``.pytest-tmp`` beside the checkout, created on first use. It belongs to the
  checkout, which is disposable, already ignored, and cleaned by ``make clean``,
  so a hardened host that mounts the first two ``noexec`` still has somewhere to
  build a fixture.

A home directory is deliberately not a candidate: it is not scratch space, and a
fixture tree left there outlives the run that made it.

Do not merge the two ways a probe can fail. A directory that refuses execution
and a probe that could not be run at all are different answers, and reading them
alike is a bug that has come back more than once. Only a ``PermissionError``
raised while starting the probe is a refusal; a write that failed or a run that
timed out is **unprobed**. ``can_execute`` answers ``False`` for both on purpose,
because its callers only decide whether to try the next candidate;
:func:`refuses_execution` is the only function that may claim a refusal.
"""

from __future__ import annotations

import contextlib
import enum
import errno
import os
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path

#: The checkout-local candidate, beside ``tests/``. See the module docstring.
SCRATCH = Path(__file__).resolve().parents[1] / ".pytest-tmp"

#: Where a temporary directory is tried, in order.
CANDIDATE_PARENTS: tuple[str | None, ...] = (None, "/dev/shm", str(SCRATCH))


def _expand(parent: str | None) -> str | None:
    """The directory to create a temporary directory inside, or None for default."""
    return str(Path(parent).expanduser()) if parent is not None else None


class _ProbeOutcome(enum.Enum):
    """What running a probe executable in a directory showed about that directory.

    A three-valued enum, rather than two booleans or loose string flags, so each
    answer is named once and a caller cannot read an unprobed result as a refusal
    by accident.
    """

    #: The filesystem started the probe and it exited cleanly.
    RUNS = "runs"
    #: The kernel refused to start the probe. A mount with ``noexec`` gives this.
    #: It is the only answer that proves the directory itself refuses execution.
    REFUSED = "refused"
    #: The probe could not be run for another reason: it could not be written,
    #: the run timed out, or the run reported another error. Nothing is known
    #: about the directory, so this must never be read as a refusal.
    UNPROBED = "unprobed"


#: How many times a probe is started while the kernel reports its file busy.
ETXTBSY_ATTEMPTS = 5
#: Pause between those starts, in seconds.
ETXTBSY_PAUSE_S = 0.05


def _start(probe: Path) -> subprocess.CompletedProcess[str]:
    """Run the probe, retrying while the kernel reports its file as busy.

    ``ETXTBSY`` ("text file busy") means another thread's fork still holds the
    probe open for writing, so the exec is refused for a moment. The fork closes
    that descriptor on its way to exec, so a short pause and another start runs
    the probe. Every other failure is raised for the caller to classify.
    """
    for attempt in range(1, ETXTBSY_ATTEMPTS + 1):
        try:
            return subprocess.run(
                [str(probe)], capture_output=True, text=True, timeout=10, check=False
            )  # noqa: S603 - argv list, no shell
        except OSError as err:
            if err.errno != errno.ETXTBSY or attempt == ETXTBSY_ATTEMPTS:
                raise
        time.sleep(ETXTBSY_PAUSE_S)
    raise AssertionError("unreachable: the last attempt returns or raises")


def _run_probe(directory: str) -> _ProbeOutcome:
    """Write a probe executable into ``directory``, run it, and classify the result.

    Keep the two failures apart: a directory the kernel refuses to run a file in,
    and a probe that could not be run at all. Only the first is proof that the
    directory refuses execution; the second is a failure to find out, and reading
    it as a refusal turns a skip into a false answer.
    """
    try:
        # mkstemp picks a name unique to this call and creates the file exclusively,
        # so no other probe in this directory can share or delete it.
        fd, name = tempfile.mkstemp(prefix="_probe-", suffix=".sh", dir=directory)
    except OSError:
        # Nothing was written, so this says nothing about execution. It is UNPROBED.
        return _ProbeOutcome.UNPROBED
    probe = Path(name)
    os.close(fd)
    try:
        try:
            probe.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            probe.chmod(0o755)
        except OSError:
            # A probe that could not be written was never run, so this says nothing
            # about execution. It is UNPROBED, never REFUSED.
            return _ProbeOutcome.UNPROBED
        try:
            done = _start(probe)
        except PermissionError:
            # Only a PermissionError raised while *starting* the probe is a refusal:
            # the kernel rejected the exec, which is what a `noexec` mount gives. A
            # timeout or any other OSError means the probe could not be run.
            return _ProbeOutcome.REFUSED
        except (OSError, subprocess.SubprocessError):
            return _ProbeOutcome.UNPROBED
    finally:
        with contextlib.suppress(OSError):
            probe.unlink()
    return _ProbeOutcome.RUNS if done.returncode == 0 else _ProbeOutcome.UNPROBED


def can_execute(directory: str) -> bool:
    """Return True when an executable file in ``directory`` can actually be run.

    A hook and a stand-in command are both executable files, so the filesystem
    they live on has to permit execution. File permissions alone do not answer it,
    which is the whole reason this function exists: on a ``noexec`` mount the mode
    says yes and the kernel says no.

    Every failure answers ``False`` rather than raising, because the caller's
    decision is to try the next candidate. ``False`` therefore covers both a
    directory that refuses execution and a probe that could not be run; a caller
    that needs the first claim alone asks :func:`refuses_execution` instead.
    """
    return _run_probe(directory) is _ProbeOutcome.RUNS


def refuses_execution(directory: str) -> bool:
    """Return True when the filesystem itself refuses to run a file in ``directory``.

    ``can_execute`` answers the same ``False`` for a mount that refuses execution
    and for a probe that failed transiently — a write it could not make, a run
    that timed out. A caller that needs the stronger claim, that the kernel really
    refused, asks this instead. Only a permission refusal from the kernel counts;
    a probe that could not be run proves nothing either way, so it answers
    ``False``. This is the only place a refusal is claimed.
    """
    return _run_probe(directory) is _ProbeOutcome.REFUSED


def _executable_candidates(
    probe: Callable[[str], bool] | None,
    parents: Sequence[str | None] | None,
) -> Iterator[str]:
    """Yield a usable directory in each candidate that permits execution.

    One candidate is tried at a time and a directory that turns out to be unusable
    is removed before the next is tried, so a host with several bad candidates
    does not accumulate a directory in each of them. The generator ends without
    yielding when no candidate works.
    """
    can_run = probe or can_execute
    seen: set[str] = set()
    for parent in CANDIDATE_PARENTS if parents is None else parents:
        base = _expand(parent)
        key = base or "default"
        if key in seen:
            continue
        seen.add(key)
        if base is not None and Path(base) == SCRATCH:
            # The checkout-local candidate is the one this helper may create. A
            # host whose temporary directories are `noexec` reaches it only if the
            # directory exists, and a fresh checkout does not have one yet.
            try:
                Path(base).mkdir(parents=True, exist_ok=True)
            except OSError:
                continue
        try:
            directory = tempfile.mkdtemp(prefix="glide-selftest-", dir=base)
        except OSError:
            continue
        if can_run(directory):
            yield str(Path(directory).resolve())
        else:
            shutil.rmtree(directory, ignore_errors=True)


def make_exec_dir(
    probe: Callable[[str], bool] | None = None,
    parents: Sequence[str | None] | None = None,
) -> str:
    """Create a directory whose scripts this host will really run, and leave it in place.

    ``probe`` is the executability check and ``parents`` is the list of candidates
    to search, both injectable so a caller can drive the rejection and exhaustion
    branches on a host whose temporary directory is in fact executable. Returns
    ``""`` when no candidate works, and does not raise.
    """
    return next(_executable_candidates(probe, parents), "")


__all__ = [
    "CANDIDATE_PARENTS",
    "can_execute",
    "make_exec_dir",
    "refuses_execution",
]
