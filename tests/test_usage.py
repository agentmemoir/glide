# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The normalised usage record, and the two CLI readers behind it.

Every fixture here is a real shape read off disk on 2026-10-06: an
``opencode session export`` document with a nested ``cache`` object, and a
Command Code JSONL line with flat ``cacheReadTokens`` names. Nothing is invented,
so a CLI that changes shape breaks a test instead of silently reporting zero.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from glide.harness.providers import provider_for
from glide.harness.usage import (
    CallUsage,
    Usage,
    call_from_mapping,
    calls_from_export,
    usage_line,
)
from glide.harness.usage_read import cmd_project_slug

# A real exported OpenCode message. `role` is absent in the export, and the
# tokens are nested under a `cache` object with the model split out separately.
OPENCODE_EXPORT = {
    "info": {"id": "ses_fake", "title": "A step"},
    "messages": [
        {
            "id": "m1",
            "type": "assistant",
            "tokens": {
                "input": 8146,
                "output": 19,
                "reasoning": 49,
                "cache": {"read": 3520, "write": 0},
            },
            "cost": 0,
            "model": {"id": "mimo-v2.6-flash-free", "providerID": "opencode"},
        },
        {"id": "m2", "type": "user", "text": "not a model call"},
        {
            "id": "m3",
            "type": "assistant",
            "tokens": {
                "input": 275,
                "output": 86,
                "cache": {"read": 651264, "write": 0},
            },
            "cost": 0.002211042,
            "model": {"id": "deepseek-v4.1-flash", "providerID": "opencode-go"},
        },
    ],
}

# A real Command Code assistant line, usage at the top level with the model
# beside it rather than inside it.
CMD_LINE = {
    "id": "619f772e-e819-44bd-bbda-b5d0f890c30f",
    "model": "deepseek/deepseek-v4-flash",
    "usage": {
        "inputTokens": 23015,
        "outputTokens": 205,
        "cacheReadTokens": 7296,
        "cacheWriteTokens": 0,
        "costUsd": 0.002502738,
    },
    "message": {"role": "assistant", "content": [{"type": "text", "text": "hi"}]},
}


class TestCallUsage:
    """Normalising the two real CLI spellings into one record."""

    def test_a_nested_cache_object_is_read(self) -> None:
        """The OpenCode shape carries cache read and write under `cache`."""
        call = call_from_mapping(
            {
                "tokens": {
                    "input": 8146,
                    "output": 19,
                    "cache": {"read": 3520, "write": 12},
                }
            }
        )
        assert call.input_tokens == 8146
        assert call.output_tokens == 19
        assert call.cached_read == 3520
        assert call.cached_write == 12

    def test_flat_cache_token_names_are_read(self) -> None:
        """The Command Code shape uses flat camelCase names."""
        call = call_from_mapping(CMD_LINE["usage"])
        assert call.input_tokens == 23015
        assert call.output_tokens == 205
        assert call.cached_read == 7296
        assert call.cached_write == 0
        assert call.cost == pytest.approx(0.002502738)

    def test_an_absent_field_is_zero_and_never_negative(self) -> None:
        """A missing or nonsensical count is 0, so a sum never needs a guard."""
        assert call_from_mapping({}) == CallUsage()
        assert call_from_mapping({"tokens": {"input": "nonsense"}}).input_tokens == 0
        assert call_from_mapping({"tokens": {"input": -5}}).input_tokens == 0

    def test_a_negative_cost_reads_as_zero(self) -> None:
        """Cost is clamped the same way, because a negative bill is not a bill."""
        assert call_from_mapping({"costUsd": -1.0}).cost == 0.0


class TestTotals:
    """Summing and deriving the ratio that decides the bill."""

    def test_the_total_sums_every_numeric_field(self) -> None:
        usage = Usage(
            (
                CallUsage(input_tokens=10, cached_read=90),
                CallUsage(input_tokens=5, cached_read=95),
            )
        )
        assert usage.total.input_tokens == 15
        assert usage.total.cached_read == 185

    def test_the_hit_rate_is_the_cached_share_of_the_prompt(self) -> None:
        """A hit costs a fraction of a miss, so this ratio is the cost driver."""
        usage = Usage((CallUsage(input_tokens=50, cached_read=950),))
        assert usage.cache_hit_rate == pytest.approx(0.95)

    def test_no_prompt_tokens_means_no_ratio(self) -> None:
        """A ratio of nothing is not 0.0, because that would read as a total miss."""
        assert Usage((CallUsage(output_tokens=10),)).cache_hit_rate is None

    def test_the_total_carries_no_single_model(self) -> None:
        """A sum has no model, so it must not borrow one."""
        usage = Usage((CallUsage(model="m"), CallUsage(model="n")))
        assert usage.total.model == ""


class TestExportReader:
    """Reading an `opencode session export` document."""

    def test_only_assistant_messages_with_tokens_become_calls(self) -> None:
        """A user turn has no tokens and is not a model call."""
        usage = calls_from_export(OPENCODE_EXPORT)
        assert len(usage.calls) == 2

    def test_the_split_model_shape_is_rejoined(self) -> None:
        """Model and provider arrive as separate keys and belong on one record."""
        usage = calls_from_export(OPENCODE_EXPORT)
        assert usage.calls[0].model == "mimo-v2.6-flash-free"
        assert usage.calls[0].provider == "opencode"
        assert usage.calls[1].provider == "opencode-go"

    def test_a_malformed_document_yields_nothing_rather_than_raising(self) -> None:
        """A shape we cannot read is an empty record, never a failed step."""
        assert calls_from_export(None).calls == ()
        assert calls_from_export({"messages": "not a list"}).calls == ()
        assert calls_from_export({"messages": [1, "two", None]}).calls == ()


class TestUsageLine:
    """The on-disk shape written into the run directory."""

    def test_one_call_renders_as_one_json_line(self) -> None:
        """One line per record keeps the file appendable while a run is going."""
        line = usage_line(Usage((CallUsage(input_tokens=1, cached_read=9),)))
        payload = json.loads(line)
        assert "\n" not in line
        assert payload["total"]["cached_read"] == 9
        assert payload["cache_hit_rate"] == pytest.approx(0.9)
        assert len(payload["calls"]) == 1


class TestProjectSlug:
    """The transcript directory name Command Code derives from a directory."""

    @pytest.mark.parametrize(
        ("cwd", "slug"),
        [
            ("/srv/work/proj", "srv-work-proj"),
            ("/srv/work/my.proj", "srv-work-my-proj"),
            ("/srv/Work/Proj", "srv-work-proj"),
            ("/srv/a b/c", "srv-a-b-c"),
        ],
        ids=["plain", "dotted", "uppercase", "space"],
    )
    def test_the_derived_slug_matches_what_the_cli_writes(
        self, cwd: str, slug: str
    ) -> None:
        """Every non-alphanumeric run becomes one dash, folded to lowercase.

        These four cases were read off the transcripts on the machine, not
        invented: a dotted path, a capitalised one, and one containing a space
        all appear there, and case folding is what makes the third match.
        """
        assert cmd_project_slug(Path(cwd)) == slug


class TestReadUsageDispatch:
    """Choosing a reader, and refusing to fail a step for telemetry."""

    def test_a_cli_without_a_reader_returns_an_empty_record(
        self, tmp_path: Path
    ) -> None:
        """Not every CLI reports usage, and that is not an error."""
        assert provider_for("agy").read_usage(tmp_path, 0).calls == ()
        assert provider_for("cursor").read_usage(tmp_path, 0).calls == ()
        assert provider_for("codex").read_usage(tmp_path, 0).calls == ()

    def test_cmd_reads_a_real_transcript(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The reader finds the transcript by directory and reads its usage."""
        slug = cmd_project_slug(tmp_path)
        root = tmp_path / "home" / ".commandcode" / "projects" / slug
        root.mkdir(parents=True)
        (root / "session.jsonl").write_text(
            json.dumps(
                {
                    "type": "session",
                    "cwd": str(tmp_path),
                    "timestamp": "2026-10-06T00:00:01.000Z",
                }
            )
            + "\n"
            + json.dumps({"message": {"role": "user"}})
            + "\n"
            + json.dumps(CMD_LINE)
            + "\n",
            encoding="utf-8",
        )
        monkeypatch.setenv("HOME", str(tmp_path / "home"))
        usage = provider_for("cmd").read_usage(tmp_path, 0)
        assert len(usage.calls) == 1
        assert usage.calls[0].cached_read == 7296
        assert usage.calls[0].model == "deepseek/deepseek-v4-flash"

    def test_an_old_transcript_is_not_this_steps_record(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The time window is the whole defence against a neighbouring session."""
        slug = cmd_project_slug(tmp_path)
        root = tmp_path / "home" / ".commandcode" / "projects" / slug
        root.mkdir(parents=True)
        transcript = root / "old.jsonl"
        transcript.write_text(json.dumps(CMD_LINE) + "\n", encoding="utf-8")
        import os

        os.utime(transcript, (0, 0))
        monkeypatch.setenv("HOME", str(tmp_path / "home"))
        usage = provider_for("cmd").read_usage(tmp_path, 1_000_000.0)
        assert usage.calls == ()
