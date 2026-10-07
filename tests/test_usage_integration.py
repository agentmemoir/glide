# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Integration paths behind the usage record, behind fake CLIs and temp homes.

Every test here is hermetic: a fake ``opencode`` on a temp ``PATH``, Command
Code transcripts under a temp ``HOME``, and no network. The risky logic lives
in these paths — directory filtering, the newest-only rule, header checks,
checkpoint exclusion, exact-name lookup, and the invoke merge — so each gets a
regression guard.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from glide.harness.launch import build_launch
from glide.harness.provider import LaunchRequest
from glide.harness.providers import provider_for
from glide.harness.registry import HarnessRef
from glide.harness.usage import Usage, calls_from_export
from glide.harness.usage_cmd import cmd_project_slug
from glide.harness.usage_read import opencode_sessions, read_opencode
from glide.invoke import record_usage

OPENCODE_EXPORT = {
    "messages": [
        {
            "id": "m1",
            "type": "assistant",
            "tokens": {"input": 10, "output": 2, "cache": {"read": 90}},
            "cost": 0,
            "model": {"id": "m", "providerID": "p"},
        }
    ]
}

CMD_USAGE_LINE = {
    "message": {"role": "assistant"},
    "usage": {
        "inputTokens": 100,
        "outputTokens": 5,
        "cacheReadTokens": 40,
        "cacheWriteTokens": 0,
        "costUsd": 0.001,
    },
    "model": "deepseek/deepseek-v4-flash",
}


def _make_fake_opencode(tmp_path: Path, listing: object, exports: object) -> Path:
    """Create a fake ``opencode`` executable answering list and export."""
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    script = bindir / "opencode"
    script.write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys\n"
        f"LISTING = {json.dumps(listing)}\n"
        f"EXPORTS = {json.dumps(exports)}\n"
        "args = sys.argv[1:]\n"
        "if len(args) >= 2 and args[0] == 'session' and args[1] == 'list':\n"
        "    print(json.dumps(LISTING))\n"
        "elif len(args) >= 3 and args[0] == 'session' and args[1] == 'export':\n"
        "    print(json.dumps(EXPORTS.get(args[2], {'messages': []})))\n"
        "else:\n"
        "    sys.exit(1)\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return bindir


def _write_cmd_transcript(
    root: Path,
    name: str,
    cwd: Path,
    timestamp: str | None,
    usage_rows: int = 1,
    extra_name: str | None = None,
) -> Path:
    """Write one cmd transcript with a session header and usage lines."""
    lines: list[str] = []
    header: dict[str, object] = {"type": "session", "cwd": str(cwd)}
    if timestamp is not None:
        header["timestamp"] = timestamp
    lines.append(json.dumps(header))
    if extra_name is not None:
        lines.append(json.dumps({"type": "session_info", "name": extra_name}))
    for _ in range(usage_rows):
        lines.append(json.dumps(CMD_USAGE_LINE))
    path = root / f"{name}.jsonl"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _use_temp_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Point HOME at a temp dir so Path.home finds the fixture transcripts."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))


class TestOpencodeDirectoryFilter:
    """The listing scopes by repository; the directory filter is ours."""

    def test_other_directory_sessions_are_ignored(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A neighbour clone's calls must never become this step's record."""
        step_dir = tmp_path / "step"
        step_dir.mkdir()
        listing = [
            {
                "id": "ses_neighbour",
                "directory": str(tmp_path / "other-clone"),
                "created": 1_700_000_000_000,
            },
            {
                "id": "ses_mine",
                "directory": str(step_dir),
                "created": 1_700_000_000_001,
            },
        ]
        exports = {"ses_neighbour": OPENCODE_EXPORT, "ses_mine": OPENCODE_EXPORT}
        bindir = _make_fake_opencode(tmp_path, listing, exports)
        monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}")
        ids = opencode_sessions(step_dir, since=0)
        assert ids == ["ses_mine"]

    def test_newest_empty_match_stays_empty(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An empty newest match is no-record, never the older neighbour."""
        step_dir = tmp_path / "step"
        step_dir.mkdir()
        listing: list[object] = [
            {
                "id": "ses_new",
                "directory": str(step_dir),
                "created": 1_700_000_000_002,
            },
            {
                "id": "ses_old",
                "directory": str(step_dir),
                "created": 1_700_000_000_001,
            },
        ]
        exports: dict[str, object] = {
            "ses_new": {"messages": []},
            "ses_old": OPENCODE_EXPORT,
        }
        bindir = _make_fake_opencode(tmp_path, listing, exports)
        monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}")
        assert read_opencode(step_dir, since=0).calls == ()

    def test_entries_without_a_directory_are_skipped(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """No directory means no proof it is this step's."""
        step_dir = tmp_path / "step"
        step_dir.mkdir()
        listing = [{"id": "ses_nodir", "created": 1_700_000_000_000}]
        bindir = _make_fake_opencode(tmp_path, listing, {"ses_nodir": OPENCODE_EXPORT})
        monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}")
        assert opencode_sessions(step_dir, since=0) == []


class TestCmdTranscriptGuards:
    """Header cwd, header time, checkpoints, and exact names."""

    def test_wrong_cwd_header_is_ignored(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Same slug, different directory: not this step's."""
        slug = cmd_project_slug(tmp_path)
        root = tmp_path / "home" / ".commandcode" / "projects" / slug
        root.mkdir(parents=True)
        _write_cmd_transcript(
            root, "other", Path("/other/dir"), "2026-10-06T00:00:02.000Z"
        )
        _write_cmd_transcript(root, "mine", tmp_path, "2026-10-06T00:00:01.000Z")
        _use_temp_home(tmp_path, monkeypatch)
        usage = provider_for("cmd").read_usage(tmp_path, 0)
        assert len(usage.calls) == 1

    def test_checkpoints_are_never_records(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A checkpoint file sharing the suffix must not become a record."""
        slug = cmd_project_slug(tmp_path)
        root = tmp_path / "home" / ".commandcode" / "projects" / slug
        root.mkdir(parents=True)
        (root / "x.checkpoints.jsonl").write_text(
            json.dumps(CMD_USAGE_LINE) + "\n", encoding="utf-8"
        )
        _use_temp_home(tmp_path, monkeypatch)
        assert provider_for("cmd").read_usage(tmp_path, 0).calls == ()

    def test_resumed_old_session_is_excluded(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An old header with a fresh mtime is a resume, not this step."""
        slug = cmd_project_slug(tmp_path)
        root = tmp_path / "home" / ".commandcode" / "projects" / slug
        root.mkdir(parents=True)
        _write_cmd_transcript(root, "resumed", tmp_path, "2020-01-01T00:00:00.000Z")
        _use_temp_home(tmp_path, monkeypatch)
        assert provider_for("cmd").read_usage(tmp_path, 1_700_000_000.0).calls == ()

    def test_exact_name_beats_newer_neighbour(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The ``-n`` label is the record; mtime order is only a fallback."""
        slug = cmd_project_slug(tmp_path)
        root = tmp_path / "home" / ".commandcode" / "projects" / slug
        root.mkdir(parents=True)
        mine = _write_cmd_transcript(
            root,
            "mine",
            tmp_path,
            "2026-10-06T00:00:01.000Z",
            extra_name="glide-s-r1-abc",
        )
        neighbour = _write_cmd_transcript(
            root, "neighbour", tmp_path, "2026-10-06T00:00:02.000Z"
        )
        assert neighbour.stat().st_mtime >= mine.stat().st_mtime
        _use_temp_home(tmp_path, monkeypatch)
        usage = provider_for("cmd").read_usage(tmp_path, 0, "glide-s-r1-abc")
        assert len(usage.calls) == 1
        assert usage.calls[0].cached_read == 40


class TestRecordUsageContract:
    """Unsupported never carries a path; recorded always does."""

    def test_unsupported_has_no_usage_file(self, tmp_path: Path) -> None:
        """Merging it must never clear a hermes path."""
        result = record_usage(tmp_path, "s", 1, "hermes", tmp_path, 0)
        assert result == {"usage": "unsupported"}
        meta: dict[str, object] = {"usage_file": "/hermes.json"}
        meta.update({k: v for k, v in result.items() if v is not None})
        assert meta["usage_file"] == "/hermes.json"

    def test_recorded_writes_one_json_line(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The file is appendable and the summary counts the calls."""
        from glide.harness.providers import provider_for

        usage = Usage(tuple(calls_from_export(OPENCODE_EXPORT).calls))

        def fake_read(
            cwd: Path, since: float, session_name: str | None = None
        ) -> Usage:
            return usage

        monkeypatch.setattr(provider_for("opencode"), "read_usage", fake_read)
        result = record_usage(tmp_path, "s", 1, "opencode", tmp_path, 0)
        assert result["usage"] == "recorded"
        assert result["usage_calls"] == 1
        lines = (tmp_path / "s-usage-r1.jsonl").read_text(encoding="utf-8").splitlines()
        assert len(lines) == 1
        assert json.loads(lines[0])["total"]["cached_read"] == 90


class TestCmdLaunchName:
    """The interactive launcher labels the session for later lookup."""

    def test_name_flag_is_present_when_named(self) -> None:
        """``-n`` carries the step's label; the pointer stays last."""
        cmd = (
            provider_for("cmd")
            .launch(
                HarnessRef("cmd", None, "m", None),
                LaunchRequest(
                    pointer="PTR",
                    stage_name="glide_stage",
                    session_name="glide-s-r1-abc",
                ),
            )
            .cmd
        )
        assert "-n" in cmd
        assert cmd[cmd.index("-n") + 1] == "glide-s-r1-abc"
        assert cmd[-1] == "PTR"

    def test_unnamed_launch_has_no_name_flag(self) -> None:
        """Existing callers without a name keep the old shape."""
        launch = provider_for("cmd").launch(
            HarnessRef("cmd", None, "m", None),
            LaunchRequest(pointer="PTR", stage_name="glide_stage"),
        )
        assert "-n" not in launch.cmd

    def test_build_launch_threads_the_name(self) -> None:
        """The dispatcher passes the label through to the cmd adapter."""
        launch = build_launch(
            HarnessRef("cmd", None, "m", None), "PTR", session_name="glide-s-r1-x"
        )
        assert "-n" in launch.cmd
