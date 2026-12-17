# Copyright 2026 Agent Memoir (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""The stored nonce footer is cut at the engine's final marker.

Source: `glide/authority.py` (`strip_nonce_footer`).
"""

from __future__ import annotations

from glide.authority import NONCE_FOOTER, strip_nonce_footer


def test_a_quoted_marker_in_the_body_is_kept() -> None:
    """The engine appends its footer last, so an earlier quote stays."""
    body = (
        "Earlier output quoted a footer:\n\n"
        "## Signal nonce for this invocation: `deadbeef`\n\n"
        "Still the body.\n"
    )
    text = body + NONCE_FOOTER.format(nonce="abcd1234")
    assert strip_nonce_footer(text) == body
