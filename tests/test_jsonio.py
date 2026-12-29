# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Tests for durable file writes and JSON I/O contracts.

Source: ``glide/jsonio.py``.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from glide.errors import Fail
from glide.jsonio import (
    _sync_dir,
    read_json,
    write_json_atomic,
)


def test_write_json_atomic_creates_file(tmp_path: Path) -> None:
    target = tmp_path / "record.json"
    write_json_atomic(target, {"hello": "world", "num": 42})
    assert target.is_file()
    assert json.loads(target.read_text(encoding="utf-8")) == {
        "hello": "world",
        "num": 42,
    }


def test_write_json_atomic_overwrites_existing(tmp_path: Path) -> None:
    target = tmp_path / "record.json"
    target.write_text('{"old": true}', encoding="utf-8")
    write_json_atomic(target, {"new": True})
    assert json.loads(target.read_text(encoding="utf-8")) == {"new": True}


def test_write_json_atomic_fsyncs_file_and_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "data.json"
    fsync_fds: list[int] = []
    real_fsync = os.fsync

    def fake_fsync(fd: int) -> None:
        fsync_fds.append(fd)
        real_fsync(fd)

    monkeypatch.setattr(os, "name", "posix")
    monkeypatch.setattr(os, "fsync", fake_fsync)

    write_json_atomic(target, {"key": "val"})

    # Must have called fsync at least twice: once on temp file, once on directory
    assert len(fsync_fds) >= 2
    assert target.is_file()
    assert json.loads(target.read_text(encoding="utf-8")) == {"key": "val"}


def test_sync_dir_skips_on_windows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    open_mock = MagicMock()
    monkeypatch.setattr(os, "name", "nt")
    monkeypatch.setattr(os, "open", open_mock)

    _sync_dir(tmp_path)
    assert open_mock.call_count == 0


def test_write_json_atomic_tolerates_dir_open_oserror(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "data.json"
    real_open = os.open

    def fail_open(path: str | bytes | int | Path, flags: int, *args: object) -> int:
        if str(path) == str(tmp_path):
            raise OSError("permission denied on dir")
        return real_open(path, flags, *args)  # type: ignore[call-overload]

    monkeypatch.setattr(os, "name", "posix")
    monkeypatch.setattr(os, "open", fail_open)

    # Should succeed despite directory open failure
    write_json_atomic(target, {"safe": True})
    assert target.is_file()
    assert json.loads(target.read_text(encoding="utf-8")) == {"safe": True}


def test_write_json_atomic_tolerates_dir_fsync_oserror(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "data.json"
    fsync_calls = 0
    real_fsync = os.fsync

    def fail_dir_fsync(fd: int) -> None:
        nonlocal fsync_calls
        fsync_calls += 1
        if fsync_calls > 1:
            raise OSError("fsync not supported on directory")
        real_fsync(fd)

    monkeypatch.setattr(os, "name", "posix")
    monkeypatch.setattr(os, "fsync", fail_dir_fsync)

    write_json_atomic(target, {"safe": True})
    assert target.is_file()
    assert json.loads(target.read_text(encoding="utf-8")) == {"safe": True}


def test_write_json_atomic_cleans_up_temp_on_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "data.json"

    def fail_fsync(fd: int) -> None:
        raise OSError("simulated I/O error during fsync")

    monkeypatch.setattr(os, "fsync", fail_fsync)

    with pytest.raises(Fail, match="cannot write data.json"):
        write_json_atomic(target, {"key": "val"})

    assert not target.exists()
    # Check that no temporary files remain in tmp_path
    remaining_files = list(tmp_path.iterdir())
    assert remaining_files == []


def test_write_json_atomic_serialization_error(tmp_path: Path) -> None:
    target = tmp_path / "bad.json"
    with pytest.raises(Fail, match="cannot write bad.json"):
        write_json_atomic(target, {"unserializable": object()})
    assert not target.exists()
    assert list(tmp_path.iterdir()) == []


def test_write_json_atomic_missing_parent_directory(tmp_path: Path) -> None:
    target = tmp_path / "nonexistent" / "doc.json"
    with pytest.raises(Fail, match="cannot write doc.json"):
        write_json_atomic(target, {"hello": "world"})
    assert not target.exists()
    assert not (tmp_path / "nonexistent").exists()
    assert list(tmp_path.iterdir()) == []


def test_write_json_atomic_relative_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    synced_dirs: list[Path] = []
    real_sync_dir = _sync_dir

    def track_sync_dir(dir_path: Path) -> None:
        synced_dirs.append(dir_path)
        real_sync_dir(dir_path)

    monkeypatch.setattr("glide.jsonio._sync_dir", track_sync_dir)
    target = Path("test_record.json")
    write_json_atomic(target, {"relative": True})

    assert target.is_file()
    assert json.loads(target.read_text(encoding="utf-8")) == {"relative": True}
    if os.name != "nt":
        assert synced_dirs == [Path()]
    assert list(tmp_path.iterdir()) == [tmp_path / target]


def test_sync_dir_skips_on_windows_for_relative_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dir_path = Path()
    empty_path = Path("")  # noqa: PTH201
    open_mock = MagicMock()
    monkeypatch.setattr(os, "name", "nt")
    monkeypatch.setattr(os, "open", open_mock)

    _sync_dir(dir_path)
    _sync_dir(empty_path)
    assert open_mock.call_count == 0


def test_sync_dir_handles_current_and_empty_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    opened: list[str] = []
    real_open = os.open

    def track_open(path: str | bytes | int | Path, flags: int, *args: object) -> int:
        opened.append(str(path))
        return real_open(path, flags, *args)  # type: ignore[call-overload]

    monkeypatch.setattr(os, "name", "posix")
    monkeypatch.setattr(os, "open", track_open)

    _sync_dir(Path())
    _sync_dir(Path(""))  # noqa: PTH201
    assert opened == [".", "."]


def test_read_json_roundtrip(tmp_path: Path) -> None:
    target = tmp_path / "test.json"
    data = {"a": 1, "b": ["x", "y"]}
    write_json_atomic(target, data)
    assert read_json(target) == data


def test_read_json_missing(tmp_path: Path) -> None:
    target = tmp_path / "missing.json"
    assert read_json(target, absent_ok=True) is None
    with pytest.raises(Fail, match="missing.json is missing"):
        read_json(target, absent_ok=False)


def test_read_json_invalid(tmp_path: Path) -> None:
    target = tmp_path / "invalid.json"
    target.write_text("{not valid json", encoding="utf-8")
    with pytest.raises(Fail, match="invalid.json does not parse"):
        read_json(target)
