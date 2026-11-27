"""Provider interface for the optional semantic check."""

from typing import Protocol


class LLMProvider(Protocol):
    """Return a text completion without exposing provider-specific details."""

    def complete(self, prompt: str, *, temperature: float) -> str:
        """Complete a prompt at the supplied sampling temperature."""
        ...
