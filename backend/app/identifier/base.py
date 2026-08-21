"""Provider-agnostic vision interface.

The rest of the app talks only to CardIdentifier. Swapping providers means
adding one subclass; nothing outside this package may import a provider SDK.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass


class VisionError(Exception):
    """Vision call failed. Message is safe to surface to the UI."""


class RateLimitError(VisionError):
    """Free-tier rate limit hit. Retry later; never fall back to a paid tier."""


@dataclass
class VisionExtraction:
    """Fields the model could read off the card photo. None = not legible."""

    name: str | None
    set_name: str | None
    card_number: str | None  # e.g. "58" from "58/102", or promo ids like "SWSH039"
    set_total: str | None  # e.g. "102" from "58/102"
    stamps: str | None  # promo/anniversary stamps, e.g. "1st Edition", gold "25"
    description: str | None  # visual description to aid print disambiguation
    confidence: str  # "high" | "medium" | "low"
    # Printed set abbreviation ("SVI", "MEW") — Scarlet & Violet era onward.
    # Enables exact catalog lookup with no disambiguation. Only the OCR
    # identifier fills this today; None otherwise.
    set_code: str | None = None


@dataclass
class CandidateCard:
    """One possible print, from the catalog, for the disambiguation step."""

    catalog_id: str
    name: str
    set_name: str
    card_number: str
    image_bytes: bytes | None  # reference image, downloaded by the caller
    image_mime: str = "image/webp"
    note: str | None = None  # caller-supplied context, e.g. "stamped reissue"


class CardIdentifier(ABC):
    @abstractmethod
    def identify(self, image_bytes: bytes, mime_type: str) -> VisionExtraction:
        """Extract legible fields + a visual description from a card photo."""

    @abstractmethod
    def pick_print(
        self,
        image_bytes: bytes,
        mime_type: str,
        candidates: list[CandidateCard],
        hint: str | None = None,
    ) -> str | None:
        """Given the photo and candidate prints, return the matching
        candidate's catalog_id, or None if none match. `hint` carries
        provider-agnostic context (e.g. stamps seen during extraction)."""
