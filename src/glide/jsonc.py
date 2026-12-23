# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Read JSON with comments and trailing commas, without changing string data."""

from __future__ import annotations

import json
from pathlib import Path

from glide.errors import Fail


def loads(text: str) -> object:
    """Decode JSONC, preserving comment and comma characters inside strings."""
    text = text.removeprefix("\ufeff")
    chars = list(text)
    index = 0
    quoted = False
    while index < len(text):
        char = text[index]
        if quoted:
            if char == "\\":
                index += 2
                continue
            if char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif text[index : index + 2] in {"//", "/*"}:
            start = index
            if text[index + 1] == "/":
                while index < len(text) and text[index] not in "\r\n":
                    index += 1
            else:
                end = text.find("*/", index + 2)
                if end < 0:
                    raise json.JSONDecodeError(
                        "Unterminated block comment", text, start
                    )
                index = end + 2
            for offset in range(start, index):
                if chars[offset] not in "\r\n":
                    chars[offset] = " "
            continue
        index += 1

    quoted = False
    index = 0
    previous = ""
    while index < len(chars):
        char = chars[index]
        if quoted:
            if char == "\\":
                index += 2
                continue
            if char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif char == "," and previous and previous not in "[{,:":
            following = index + 1
            while following < len(chars) and chars[following] in " \t\r\n":
                following += 1
            if following < len(chars) and chars[following] in "]}":
                chars[index] = " "
        if char not in " \t\r\n":
            previous = char
        index += 1
    decoded: object = json.loads("".join(chars))
    return decoded


def read_jsonc(path: Path, *, absent_ok: bool = True) -> object | None:
    """Return absent files as None; reject present unreadable or malformed files."""
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        if absent_ok:
            return None
        raise Fail(f"{path} is missing") from None
    except (OSError, UnicodeError) as err:
        raise Fail(f"{path} unreadable ({err})") from None
    try:
        return loads(raw)
    except (ValueError, RecursionError) as err:
        raise Fail(f"{path} does not parse ({err})") from None
