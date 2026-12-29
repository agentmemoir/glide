# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Where a run lives: its run directory, which must sit inside the repository.

Only ``--run-root`` moves that boundary: it names another existing folder, and the
run directory must then sit inside that folder instead.

The run directory is formatted from pipeline and input values. With ``--fresh``
every entry in it is moved aside, so a directory that is the repository itself,
lies outside it, belongs to git, or holds files but no glide run is refused before
anything is created or moved.
"""

from __future__ import annotations

import re
from pathlib import Path, PurePath
from string import Formatter
from typing import Any

from glide.errors import Fail
from glide.examine import refuse_nul_path
from glide.pipeline import Pipeline

# The files only a glide run writes. One of them proves that a directory is a run
# directory; --fresh moves them last, so a stopped archive keeps the proof.
RUN_MARKERS = frozenset({"run.json", "resume.json", "ledger.json", "harnesses.json"})

# What glide itself may leave in a directory that never held a run.
_START_FILES = frozenset({".glide.lock", "result.json"})


def resolve_run_root(given: str | None) -> Path | None:
    """Resolve the folder named with ``--run-root``.

    Args:
        given: The flag's value, or ``None`` when the flag is absent.

    Returns:
        The resolved folder, or ``None`` when the flag is absent.

    Raises:
        Fail: The value names no existing folder, or a ``.git`` directory or a
            folder inside one.
    """
    if given is None:
        return None
    # An empty value is an unset variable in a script, not the current directory.
    try:
        found = bool(given) and Path(given).is_dir()
    except OSError as err:
        raise Fail(f"--run-root cannot be examined: {err}") from err
    if not found:
        raise Fail(f"--run-root must be an existing folder, not {given!r}")
    declared = Path(given).absolute()
    root = declared.resolve()
    if _has_git_part(declared) or _has_git_part(root):
        raise Fail(f"--run-root must not be a .git directory or inside one: {given}")
    return root


def resolve_run_dir(
    pipe: Pipeline,
    repo: Path,
    inputs: dict[str, Any],
    fresh: bool = False,
    run_root: Path | None = None,
) -> Path:
    """Resolve the run directory, which must lie strictly inside its root.

    The root is the repository, or the ``--run-root`` folder when one is named.

    Args:
        pipe: The validated pipeline, whose ``run_dir`` template is formatted.
        repo: The repository root.
        inputs: The resolved input values.
        fresh: Whether the run will move the directory's content aside.
        run_root: The resolved ``--run-root`` folder, or ``None``.

    Returns:
        The resolved run directory.

    Raises:
        Fail: The formatted path holds a NUL character, the template resolves to
            the root itself or outside it, or to a directory that holds the
            repository, an input leaves the place the template gives it, the
            directory belongs to git, or ``fresh`` would move files that no glide
            run wrote.
    """
    formatted = pipe.format_run_dir(inputs)
    refuse_nul_path(formatted, "run_dir")
    _check_inputs(pipe.run_dir, formatted, inputs)
    root = repo if run_root is None else run_root
    declared = root / formatted
    run_dir = declared.resolve()
    if run_dir == root or not run_dir.is_relative_to(root):
        place = "the repository" if run_root is None else f"--run-root {root}"
        raise Fail(
            f"run_dir {pipe.run_dir!r} must resolve inside {place}, not {run_dir}"
        )
    refuse_git_dir("run_dir", declared, root)
    if run_root is not None:
        _refuse_checkout(pipe.run_dir, run_dir, repo)
    if fresh:
        _require_run(run_dir)
    return run_dir


def _refuse_checkout(template: str, run_dir: Path, repo: Path) -> None:
    """Refuse a run directory that holds the repository or is a git checkout.

    A run root may hold either, and ``--fresh`` moves the whole run directory.
    Folders are compared as files, so another spelling of one is still that one.

    Raises:
        Fail: The directory is one of the two, or cannot be examined.
    """
    try:
        if any(_is_same(run_dir, place) for place in (repo, *repo.parents)):
            raise Fail(f"run_dir {template!r} must not hold the repository: {run_dir}")
        (run_dir / ".git").lstat()
    except (FileNotFoundError, NotADirectoryError):
        return
    except OSError as err:
        raise Fail(f"run directory {run_dir} cannot be examined ({err})") from err
    raise Fail(f"run_dir {template!r} must not be a git checkout: {run_dir}")


def _is_same(run_dir: Path, place: Path) -> bool:
    """Compare two folders as files. One that is not there is not the other.

    A missing ``--repo`` must not end the check before its parents and ``.git``.
    """
    try:
        return run_dir.samefile(place)
    except (FileNotFoundError, NotADirectoryError):
        return False


def refuse_git_dir(name: str, path: Path, repo: Path) -> None:
    """Refuse a directory that is a ``.git`` directory or lies inside one.

    A path inside the repository is judged from the repository root down, because
    the repository may itself be checked out below a ``.git`` directory.

    Args:
        name: The pipeline key that names the directory.
        path: The directory, before symbolic links are resolved.
        repo: The repository root, or the ``--run-root`` folder.

    Raises:
        Fail: The path, as written or resolved, has a ``.git`` part.
    """
    for place in (path, path.resolve()):
        below = place.relative_to(repo) if place.is_relative_to(repo) else place
        if _has_git_part(below):
            raise Fail(f"{name} must not be a .git directory or inside one: {path}")


def _has_git_part(path: Path) -> bool:
    """Report whether a path names a ``.git`` directory or a place inside one."""
    return any(part.casefold() == ".git" for part in path.parts)


def _check_inputs(template: str, formatted: str, inputs: dict[str, Any]) -> None:
    """Refuse an input that leaves the place the ``run_dir`` template gives it."""
    for name in _template_inputs(template):
        value = PurePath(str(inputs[name]))
        if value.is_absolute() or ".." in value.parts:
            raise Fail(
                f"input {name!r} is used in run_dir, so it must not be an absolute "
                f"path or hold a '..' segment, got {str(value)!r}"
            )
    # Two harmless pieces can still meet as "..", for example ".{name}" and "./x".
    if PurePath(formatted).parts.count("..") > PurePath(template).parts.count(".."):
        raise Fail(f"the inputs add a '..' segment to run_dir: {formatted!r}")


def _template_inputs(template: str) -> list[str]:
    """Return the input names a format template reads, nested ones included."""
    names: list[str] = []
    for _literal, field, spec, _conversion in Formatter().parse(template):
        if field:
            names.append(re.split(r"[.\[]", field, maxsplit=1)[0])
        names += _template_inputs(spec or "")
    return names


def _require_run(run_dir: Path) -> None:
    """Refuse to start over in a directory whose files no glide run wrote."""
    try:
        found = {child.name for child in run_dir.iterdir()}
    except FileNotFoundError:
        return
    except OSError as err:
        raise Fail(f"run directory {run_dir} cannot be read ({err})") from err
    if found - _START_FILES and not found & RUN_MARKERS:
        raise Fail(
            f"--fresh would move the files in {run_dir}, but no glide run wrote "
            "them; run without --fresh, or choose another run directory"
        )
