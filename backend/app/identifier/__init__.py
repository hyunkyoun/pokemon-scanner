from .base import CandidateCard, CardIdentifier, RateLimitError, VisionError, VisionExtraction
from .claude import ClaudeCardIdentifier
from .gemini import GeminiCardIdentifier
from .hybrid import HybridCardIdentifier
from .ocr import OcrCardIdentifier


def make_identifier(provider: str | None = None, model: str | None = None) -> CardIdentifier:
    """Build the configured identifier. Everything outside this package
    selects providers only through this factory."""
    from ..config import IDENTIFIER_PROVIDER, OCR_FALLBACK_PROVIDER

    provider = (provider or IDENTIFIER_PROVIDER).lower()
    if provider == "gemini":
        return GeminiCardIdentifier(model=model) if model else GeminiCardIdentifier()
    if provider == "claude":
        return ClaudeCardIdentifier(model=model) if model else ClaudeCardIdentifier()
    if provider == "ocr":
        return OcrCardIdentifier()
    if provider == "hybrid":
        fallback = OCR_FALLBACK_PROVIDER.lower()
        if fallback not in ("claude", "gemini"):
            raise ValueError(
                f"OCR_FALLBACK_PROVIDER must be 'claude' or 'gemini', not {fallback!r}"
            )
        return HybridCardIdentifier(
            OcrCardIdentifier(), lambda: make_identifier(fallback, model)
        )
    raise ValueError(
        f"Unknown identifier provider: {provider!r} (use 'claude', 'gemini', 'ocr', or 'hybrid')"
    )


__all__ = [
    "CandidateCard",
    "CardIdentifier",
    "ClaudeCardIdentifier",
    "GeminiCardIdentifier",
    "HybridCardIdentifier",
    "OcrCardIdentifier",
    "RateLimitError",
    "VisionError",
    "VisionExtraction",
    "make_identifier",
]
