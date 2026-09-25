# Copyright 2026 Agent Memoir Developers (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Provider and model alias tables.

An alias lets a stage file write a short, readable id
(``opencode:go/deepseek-v4.1-flash@high``) while the CLI receives the exact slug
its own registry expects. Two rules make the tables safe:

* **Aliases are scoped to one CLI.** They are an opencode feature. Applying
  opencode's tables to another CLI would rewrite an id the other CLI already
  understands, so a foreign provider word stays untouched.
* **Model aliases are keyed by the *resolved* provider.** Every registry names
  the same model its own way. One global model table would send the wrong slug
  to at least one provider, because the same short word means a different full
  slug at each.

A missing entry is identity, not an error: the model part is already the full
slug the CLI wants.
"""

from __future__ import annotations

# Provider aliases, resolved before invoking, per CLI.
OPENCODE_PROVIDER_ALIASES: dict[str, str] = {
    "go": "opencode-go",
    "together": "togetherai",
}

# Model aliases, keyed by resolved provider. See the module docstring for why
# the key is the provider and not the model.
OPENCODE_MODEL_ALIASES: dict[tuple[str, str], str] = {
    ("togetherai", "glm-5.3-flash"): "zai-org/GLM-5.3-Flash",
    ("togetherai", "deepseek-v4.1-flash"): "deepseek-ai/DeepSeek-V4.1-Flash",
    ("openrouter", "deepseek-v4.1-flash"): "deepseek/deepseek-v4.1-flash",
}

# The CLI whose tables above are scoped to.
_ALIAS_CLI = "opencode"


def resolve_provider(cli: str, provider: str | None) -> str | None:
    """Expand a provider alias, for the CLI that defines aliases only.

    Args:
        cli: The CLI word from the harness id.
        provider: The provider as written, or ``None``.

    Returns:
        The provider the CLI expects, or the input unchanged.
    """
    if cli == _ALIAS_CLI:
        return OPENCODE_PROVIDER_ALIASES.get(provider, provider)  # type: ignore[arg-type]
    return provider


def resolve_model(cli: str, provider: str | None, model: str) -> str:
    """Expand a model alias, keyed by the *resolved* provider.

    Call this with the provider already passed through
    :func:`resolve_provider`; the key is the resolved name.

    Args:
        cli: The CLI word from the harness id.
        provider: The resolved provider, or ``None``.
        model: The model as written.

    Returns:
        The slug the CLI expects, or the input unchanged.
    """
    if cli == _ALIAS_CLI and provider is not None:
        return OPENCODE_MODEL_ALIASES.get((provider, model), model)
    return model


__all__ = [
    "OPENCODE_MODEL_ALIASES",
    "OPENCODE_PROVIDER_ALIASES",
    "resolve_model",
    "resolve_provider",
]
