# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""What ``glide --version`` reports, and where the number comes from.

The import package and the distribution are named separately, so the version
cannot be looked up by the import name. On a clean install of the published
distribution that lookup fails and the command reports ``unknown``, which is the
worst possible answer from the first command a new user runs. The identity used
here is the console script, because that is what the operator actually runs.
"""

from __future__ import annotations

from importlib.metadata import Distribution
from typing import Any, cast

import pytest

from glide.cliparse import version


class _EntryPoint:
    """The attributes the lookup reads from an entry point."""

    group = "console_scripts"

    def __init__(self, name: str, target: str = "glide.cli:main") -> None:
        """Keep the script name and the object it runs.

        Args:
            name: The console script this entry point installs.
            target: The ``module:callable`` the script runs.
        """
        self.name = name
        self.value = target


class _FakeDist:
    """A distribution with a version and the console scripts it installs."""

    def __init__(self, text: str, entry_points: list[Any]) -> None:
        """Keep the version text and the script list.

        Args:
            text: The version string this distribution reports.
            entry_points: Its entry points.
        """
        self.version = text
        self.entry_points = entry_points


def _dist(text: str, script: str, target: str = "glide.cli:main") -> Distribution:
    """Return a stand-in distribution that installs one console script.

    Args:
        text: The version string to report.
        script: The console script name to install.
        target: The object the script runs.

    Returns:
        The stand-in, shaped like the metadata object the lookup reads.
    """
    return cast(Distribution, _FakeDist(text, [cast(Any, _EntryPoint(script, target))]))


class TestVersionLookup:
    """The number comes from the distribution behind the command."""

    def test_the_number_comes_from_the_distribution_that_owns_the_command(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A distribution is found by its script, never by the import name."""
        monkeypatch.setattr(
            "importlib.metadata.distributions", lambda: iter([_dist("9.9.9", "glide")])
        )
        assert version() == "9.9.9"

    def test_a_distribution_without_this_command_reports_unknown(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Some other package's script must not answer for this one."""
        monkeypatch.setattr(
            "importlib.metadata.distributions", lambda: iter([_dist("1.0.0", "other")])
        )
        assert version() == "unknown"

    def test_another_tools_glide_command_is_not_this_one(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A command named ``glide`` that runs another module must not answer.

        Another installed tool may ship its own ``glide`` script. Matching on the
        name alone would report that tool's version, so the script must point back
        into this package.
        """
        monkeypatch.setattr(
            "importlib.metadata.distributions",
            lambda: iter([_dist("2.0.0", "glide", "someone_else.cli:main")]),
        )
        assert version() == "unknown"

    def test_the_installed_command_reports_a_real_version(self) -> None:
        """The environment running the suite is an install, so it has a number."""
        assert version() != "unknown"
