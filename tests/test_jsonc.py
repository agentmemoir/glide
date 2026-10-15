# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""JSONC contracts from the harness-overlay format's parser requirements."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from glide.errors import Fail
from glide.jsonc import loads, read_jsonc


@pytest.mark.parametrize(
    "text, expected",
    [
        ('// header\n{"a": 1} // end', {"a": 1}),
        ('// header\r{"a": 1}', {"a": 1}),
        ('{/* inline */"a": /* multi\nline */ 1}', {"a": 1}),
        ('{"a": [1, 2, /* last */],}', {"a": [1, 2]}),
        ('\ufeff{"a": 1}', {"a": 1}),
        ('["//", "/*", ",]", ",}"]', ["//", "/*", ",]", ",}"]),
        (
            r'{"a": "quote\"//still string", "b": "slash\\/*"}',
            {"a": 'quote"//still string', "b": "slash\\/*"},
        ),
        ("[true, false, null,]", [True, False, None]),
    ],
)
def test_loads_preserves_values(text: str, expected: object) -> None:
    assert loads(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "",
        " ",
        "/",
        "/* unfinished",
        '{"a": 1} garbage',
        "[1/* split */2]",
        "[,]",
        "{,}",
        "[1,,]",
        '{"a":}',
        '"unterminated',
        "/* only a comment */",
    ],
)
def test_loads_rejects_malformed_documents(text: str) -> None:
    with pytest.raises(json.JSONDecodeError):
        loads(text)


def test_read_absent_file_is_optional(tmp_path: Path) -> None:
    path = tmp_path / "missing.jsonc"
    assert read_jsonc(path) is None
    assert not path.exists()
    with pytest.raises(Fail, match="missing.jsonc.*missing"):
        read_jsonc(path, absent_ok=False)


@pytest.mark.parametrize("content", [b"/", b"\xff"])
def test_read_rejects_bad_files_with_path(tmp_path: Path, content: bytes) -> None:
    path = tmp_path / "bad.jsonc"
    path.write_bytes(content)
    with pytest.raises(Fail, match="bad.jsonc"):
        read_jsonc(path)


def test_read_directory_fails_closed(tmp_path: Path) -> None:
    with pytest.raises(Fail, match="unreadable"):
        read_jsonc(tmp_path)
