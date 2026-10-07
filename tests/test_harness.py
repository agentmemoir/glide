# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Tests for the harness CLI adapters.

Source: ``glide/harness/registry.py``, the ``providers/`` package, and
``launch.py``. These are the tests that cannot live in a hermetic suite as
*runtime* behaviour, because they are the seam to the real CLIs — so they are
pinned here as pure functions, with no CLI installed and nothing spawned.
"""

from __future__ import annotations

from collections.abc import Callable

import pytest

from glide.errors import Fail
from glide.harness.launch import resolve_harness
from glide.harness.provider import HarnessRef
from glide.harness.providers import PROVIDERS, provider_for
from glide.harness.registry import (
    EFFORTS,
    KNOWN_CLIS,
    binary_for,
    is_harness_available,
    parse_harness,
    select_harness,
)

Lookup = Callable[[str], str | None]


def only(*present: str) -> Lookup:
    """Return a PATH lookup that finds only the named executables.

    Args:
        *present: The executable names to report as found.

    Returns:
        The lookup callable.
    """
    found = set(present)
    return lambda name: f"/stub/bin/{name}" if name in found else None


class TestParsing:
    """A harness id is the only place a model is named."""

    def test_full_form(self) -> None:
        """``<cli>:<provider>/<model>[@<effort>]`` parses into its four parts."""
        assert parse_harness("opencode:together/glm-5.3-flash@high") == HarnessRef(
            "opencode", "together", "glm-5.3-flash", "high"
        )

    def test_provider_is_optional(self) -> None:
        """A bare model after the cli word is valid."""
        assert parse_harness("cmd:gpt-5.5") == HarnessRef("cmd", None, "gpt-5.5", None)

    def test_effort_is_optional(self) -> None:
        """So is the effort suffix."""
        assert parse_harness("agy:gemini-3.8-flash-high").effort is None

    def test_model_may_contain_slashes(self) -> None:
        """Only the *first* slash separates provider from model.

        Source: registry.py, "Provider is the segment before the first ``/``".
        Getting this wrong truncates ``zai-org/GLM-5.3`` to ``GLM-5.3``.
        """
        ref = parse_harness("opencode:togetherai/zai-org/GLM-5.3-Flash")
        assert (ref.provider, ref.model) == ("togetherai", "zai-org/GLM-5.3-Flash")

    def test_effort_is_taken_after_the_last_at(self) -> None:
        """A model may itself contain an ``@``; the effort is the last segment."""
        assert parse_harness("opencode:go/m@max").effort == "max"

    @pytest.mark.parametrize(
        "bad", ["nosuffix", "opencode:", "opencode:/m", "opencode:p/"]
    )
    def test_malformed_ids_are_refused(self, bad: str) -> None:
        """A malformed id must fail at validation, not at launch."""
        with pytest.raises(Fail, match="bad harness ref|want"):
            parse_harness(bad)

    def test_unknown_effort_is_a_config_error(self) -> None:
        """An unrecognised effort would reach the CLI as a typo and fail later.

        Source: registry.py, "A present but unknown ``@effort`` is a config error".
        """
        with pytest.raises(Fail, match="unknown effort 'turbo'"):
            parse_harness("opencode:go/m@turbo")

    def test_every_documented_effort_parses(self) -> None:
        """The effort table and the parser must not drift apart."""
        for effort in EFFORTS:
            assert parse_harness(f"opencode:go/m@{effort}").effort == effort

    def test_every_known_cli_has_a_provider_binary(self) -> None:
        """The binary mapping comes from each provider, so the two cannot drift.

        A CLI with no provider would fall through to its own name, which is right
        for some and silently wrong for the rest.
        """
        assert {provider.cli for provider in PROVIDERS} == KNOWN_CLIS
        for provider in PROVIDERS:
            assert binary_for(provider.cli) == provider.binary


class TestBinaryMapping:
    """The CLI word maps to the executable ``which`` must find."""

    @pytest.mark.parametrize(
        ("harness", "expected"),
        [
            ("cursor:model", "agent"),
            ("agy:model", "agy"),
            ("hermes:model", "hermes"),
            ("opencode:go/m@high", "opencode"),
            ("cmd:model", "cmd"),
            ("claude:model", "claude"),
            ("cline:model", "cline"),
            ("codex:model", "codex"),
        ],
    )
    def test_mapping(self, harness: str, expected: str) -> None:
        """``cursor`` is driven through the ``agent`` binary; the rest are literal."""
        assert binary_for(harness) == expected

    def test_bare_cli_word_maps_to_itself(self) -> None:
        """A harness id may be just the CLI word, for a model-less entry."""
        assert binary_for("opencode") == "opencode"


class TestAvailability:
    """Availability is binary presence, and nothing else."""

    def test_installed_cli_is_available(self) -> None:
        """The normal case."""
        assert is_harness_available("opencode:go/m@high", only("opencode"))

    def test_absent_cli_is_not_available(self) -> None:
        """A CLI that is not on PATH is unavailable, whatever its model says."""
        assert not is_harness_available("agy:m", only("opencode"))

    def test_availability_ignores_the_model(self) -> None:
        """A bad model is the CLI's own config error, never a silent skip.

        Source: registry.py, "Availability deliberately ignores the model and the
        effort: the CLI reports a bad pair itself, before any inference, and that
        must stay a hard config error rather than becoming a silent skip."
        """
        assert is_harness_available("opencode:go/no-such-model@high", only("opencode"))

    def test_availability_ignores_the_effort(self) -> None:
        """Same reasoning for an unsupported effort."""
        assert is_harness_available("opencode:go/m@max", only("opencode"))


class TestSelection:
    """Rotation walks from an offset and wraps, skipping missing entries."""

    def test_available_head_is_used(self) -> None:
        """No skip when the head is installed."""
        assert select_harness(["opencode:go/a@high", "agy:b"], 0, only("opencode")) == 0

    def test_missing_head_uses_the_next_entry(self) -> None:
        """The walk passes over the missing head and takes the next one."""
        picked = select_harness(
            ["agy:a", "opencode:go/b@high", "cmd:c"], 0, only("opencode")
        )
        assert picked == 1

    def test_walks_past_a_missing_tail(self) -> None:
        """The offset wraps, so a missing tail falls back to the head."""
        assert select_harness(["opencode:go/b@high", "agy:a"], 1, only("opencode")) == 0

    def test_none_available_returns_none(self) -> None:
        """``None`` is the fail-closed halt, never a fallback to a missing CLI."""
        assert select_harness(["agy:a", "cmd:c"], 0, only()) is None

    def test_offset_beyond_the_list_wraps(self) -> None:
        """A counter larger than the list must wrap rather than fall off the end."""
        assert select_harness(["agy:a", "agy:b"], 5, only("agy")) == 1


class TestAliasScoping:
    """Aliases belong to one CLI, and are keyed by the *resolved* provider."""

    def test_provider_alias_expands_for_its_own_cli(self) -> None:
        """The short provider forms the stage files use."""
        assert provider_for("opencode").resolve_provider("go") == "opencode-go"
        assert provider_for("opencode").resolve_provider("together") == "togetherai"

    def test_provider_alias_does_not_leak_to_another_cli(self) -> None:
        """Applying opencode's table elsewhere would rewrite an id that CLI
        already understands."""
        assert provider_for("cmd").resolve_provider("go") == "go"
        assert provider_for("cmd").resolve_provider("together") == "together"

    def test_model_alias_is_keyed_by_resolved_provider(self) -> None:
        """The same short word means a different full slug at each registry."""
        assert (
            provider_for("opencode").resolve_model("togetherai", "glm-5.3-flash")
            == "zai-org/GLM-5.3-Flash"
        )
        assert (
            provider_for("opencode").resolve_model("openrouter", "deepseek-v4.1-flash")
            == "deepseek/deepseek-v4.1-flash"
        )

    def test_unmapped_model_is_identity(self) -> None:
        """The model part is already the full slug the CLI wants."""
        assert (
            provider_for("opencode").resolve_model("togetherai", "other-model")
            == "other-model"
        )

    def test_model_alias_does_not_leak_to_another_cli(self) -> None:
        """Same scoping rule, same reason."""
        assert (
            provider_for("cmd").resolve_model("togetherai", "glm-5.3-flash")
            == "glm-5.3-flash"
        )

    def test_resolve_harness_applies_both_tables(self) -> None:
        """The end-to-end path a stage's harness id takes before launch."""
        ref = resolve_harness("opencode:go/deepseek-v4.1-flash@high")
        assert (ref.provider, ref.model) == ("opencode-go", "deepseek-v4.1-flash")
        assert ref.qualified == "opencode-go/deepseek-v4.1-flash"

    def test_go_provider_models_are_bare_slugs(self) -> None:
        """That registry already spells them fully, so nothing expands."""
        assert (
            provider_for("opencode").resolve_model("opencode-go", "deepseek-v4.1-flash")
            == "deepseek-v4.1-flash"
        )
