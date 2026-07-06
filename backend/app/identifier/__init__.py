from .base import CandidateCard, CardIdentifier, RateLimitError, VisionError, VisionExtraction
from .claude import ClaudeCardIdentifier
from .gemini import GeminiCardIdentifier


def make_identifier(provider: str | None = None, model: str | None = None) -> CardIdentifier:
    """Build the configured vision provider. Everything outside this package
    selects providers only through this factory."""
    from ..config import IDENTIFIER_PROVIDER

    provider = (provider or IDENTIFIER_PROVIDER).lower()
    if provider == "gemini":
        return GeminiCardIdentifier(model=model) if model else GeminiCardIdentifier()
    if provider == "claude":
        return ClaudeCardIdentifier(model=model) if model else ClaudeCardIdentifier()
    raise ValueError(f"Unknown identifier provider: {provider!r} (use 'claude' or 'gemini')")


__all__ = [
    "CandidateCard",
    "CardIdentifier",
    "ClaudeCardIdentifier",
    "GeminiCardIdentifier",
    "RateLimitError",
    "VisionError",
    "VisionExtraction",
    "make_identifier",
]
