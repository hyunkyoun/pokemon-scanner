"""OCR-first identifier with vision-model fallback.

Modern cards print a set code, so most scans resolve deterministically at
zero API cost. The vision provider is only consulted when OCR can't read
a name (bad angle, vintage foil) or when print disambiguation needs to
compare artwork/stamps — exactly the cases OCR is blind to.

The fallback provider is built lazily: with no API key configured, pure
OCR scans still work; only the fallback paths raise.
"""

from .base import CandidateCard, CardIdentifier, VisionExtraction


class HybridCardIdentifier(CardIdentifier):
    def __init__(self, ocr: CardIdentifier, make_fallback):
        self._ocr = ocr
        self._make_fallback = make_fallback  # () -> CardIdentifier, may raise VisionError
        self._fallback: CardIdentifier | None = None

    def _vision(self) -> CardIdentifier:
        if self._fallback is None:
            self._fallback = self._make_fallback()
        return self._fallback

    def identify(self, image_bytes: bytes, mime_type: str) -> VisionExtraction:
        extraction = self._ocr.identify(image_bytes, mime_type)
        # A readable name is enough to proceed: catalog narrowing tolerates
        # missing fields. No name means OCR failed — hand over to vision.
        if extraction.name:
            return extraction
        return self._vision().identify(image_bytes, mime_type)

    def pick_print(
        self,
        image_bytes: bytes,
        mime_type: str,
        candidates: list[CandidateCard],
        hint: str | None = None,
    ) -> str | None:
        return self._vision().pick_print(image_bytes, mime_type, candidates, hint)
