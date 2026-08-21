"""Deterministic OCR implementation of CardIdentifier (RapidOCR, fully
local, no API key, ~free per scan).

Reads the card name from the top strip and the collector line (number,
set total, and — on Scarlet & Violet era cards — the printed set
abbreviation like "SVI") from the bottom strip. With a set code + number
the catalog lookup is exact and no vision model is needed at all.

What OCR cannot do: compare artwork (pick_print always returns None) or
see commemorative stamps, so vintage reprint disambiguation still needs a
vision provider — use IDENTIFIER_PROVIDER=hybrid for OCR-first with
vision fallback.
"""

import re
from dataclasses import dataclass

import cv2
import numpy as np

from .base import CandidateCard, CardIdentifier, VisionError, VisionExtraction


@dataclass
class Line:
    """One OCR-detected text line with its position and glyph height."""

    text: str
    score: float
    cx: float
    cy: float
    height: float

# Fraction of card height scanned for the name / collector line.
TOP_STRIP = 0.16
BOTTOM_STRIP = 0.12
UPSCALE = 3.0  # collector-line text is ~2mm; upscaling helps OCR a lot
# RapidOCR's text DETECTOR downscales its input to this side length before
# looking for text boxes. The default (736) silently threw away our strip
# upscaling and made it miss the tiny set-code print entirely; raise it so
# the upscaled strip actually reaches the detector at full resolution.
DET_SIDE_LIMIT = 2560
MIN_NAME_SCORE = 0.65
# Numbers on holo/foil backgrounds OCR with lower confidence; a misread
# here degrades to broader narrowing rather than a wrong answer.
MIN_NUMBER_SCORE = 0.5

# "4/102", "013/198", "4a/102" (reprint suffix). No leading \b: at low
# resolution OCR fuses the set code into the number ("GMEWEM199/165").
NUMBER_RE = re.compile(r"(\d{1,3}[a-zA-Z]?)\s*/\s*(\d{1,3})\b")
# Promo numbers: "SWSH039", "SVP 013"
PROMO_RE = re.compile(r"\b(SWSH|SVP|XY|SM|BW|HGSS|DP)\s?(\d{2,3})\b", re.IGNORECASE)
# Printed set abbreviation, possibly fused with the language marker by
# OCR: "SVI", "SVIEN", "MEW EN". Set codes are 2-4 caps/digits.
SET_CODE_RE = re.compile(r"\b([A-Z]{2,4}\d?)(?:[-\s]?EN)?\b")
# Tokens that appear near the collector line but are never set codes
# ("LLUS" variants are OCR misreads of "Illus."). A false positive is
# harmless — it fails catalog validation — this just avoids the lookup.
NOT_SET_CODES = {"EN", "HP", "LV", "GX", "EX", "TAG", "TEAM", "STAFF", "LLUS", "ILUS", "ILLUS"}
# Header words that are never the card's name (checked against the raw
# line, so "STAGE2" is caught before digit-stripping turns it into "STAGE").
NOT_NAMES = re.compile(
    r"^(basic|stage|mega|item|supporter|stadium|trainer|energy|evolves|put\b)", re.IGNORECASE
)
# "Charizardex" -> "Charizard ex": OCR drops the space before the rank
# suffix; the catalog spells it with one.
RANK_SUFFIX_RE = re.compile(r"(?<=[a-z])(ex|EX|GX|V|VMAX|VSTAR)$")


class OcrCardIdentifier(CardIdentifier):
    """Lazy-loads the RapidOCR engine on first use (model init ~1s)."""

    def __init__(self) -> None:
        self._engine = None

    def _ocr(self, img: np.ndarray) -> list["Line"]:
        if self._engine is None:
            try:
                from rapidocr_onnxruntime import RapidOCR
            except ImportError as e:
                raise VisionError(
                    "OCR provider needs the rapidocr-onnxruntime package "
                    "(pip install rapidocr-onnxruntime)."
                ) from e
            # det_model_path=None works around the library's kwargs updater,
            # which requires the key to be present when any det_* is passed.
            self._engine = RapidOCR(
                det_model_path=None,
                det_limit_side_len=DET_SIDE_LIMIT,
                det_limit_type="max",
            )
        result, _ = self._engine(img)
        out = []
        for box, text, score in result or []:
            xs = [p[0] for p in box]
            ys = [p[1] for p in box]
            out.append(
                Line(
                    text=text.strip(),
                    score=float(score),
                    cx=sum(xs) / 4,
                    cy=sum(ys) / 4,
                    height=max(ys) - min(ys),
                )
            )
        return out

    def identify(self, image_bytes: bytes, mime_type: str) -> VisionExtraction:
        img = cv2.imdecode(np.frombuffer(image_bytes, np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            raise VisionError("Could not decode image for OCR.")

        # Normalize: if a card-shaped region is found, deskew to it — OCR
        # accuracy on the tiny collector line depends on straight text.
        from ..cardfinder import find_cards

        crops = find_cards(image_bytes)
        if len(crops) == 1 and crops[0] is not image_bytes:
            img = cv2.imdecode(np.frombuffer(crops[0], np.uint8), cv2.IMREAD_COLOR)

        h = img.shape[0]
        top = img[: int(h * TOP_STRIP)]
        bottom = img[int(h * (1 - BOTTOM_STRIP)) :]
        bottom = cv2.resize(bottom, None, fx=UPSCALE, fy=UPSCALE, interpolation=cv2.INTER_CUBIC)

        name = self._read_name(self._ocr(top))
        number, total, set_code = self._read_collector_line(
            self._ocr(bottom), strip_height=bottom.shape[0]
        )

        if name and number:
            confidence = "high"
        elif name:
            confidence = "medium"
        else:
            confidence = "low"
        return VisionExtraction(
            name=name,
            set_name=None,
            card_number=number,
            set_total=total,
            stamps=None,  # OCR cannot see stamps — the hybrid provider's
            description=None,  # vision fallback covers those cases
            confidence=confidence,
            set_code=set_code,
        )

    def pick_print(
        self,
        image_bytes: bytes,
        mime_type: str,
        candidates: list[CandidateCard],
        hint: str | None = None,
    ) -> str | None:
        return None  # OCR cannot compare artwork; caller degrades to "low"

    @staticmethod
    def _read_name(lines: list["Line"]) -> str | None:
        """The name is the TALLEST text in the header — it's printed larger
        than the stage badge, HP, and the "Evolves from ..." line, which
        also protects against those lines OCR-ing too garbled for the
        word filter to catch."""
        candidates = []
        for line in lines:
            if line.score < MIN_NAME_SCORE or len(line.text) < 3 or NOT_NAMES.match(line.text):
                continue
            cleaned = re.sub(r"\s*(HP\s*)?\d+\s*$", "", line.text).strip()  # "Pikachu 60" -> "Pikachu"
            cleaned = re.sub(r"^\W+|\W+$", "", cleaned)
            # No card name starts with a digit — rejects HP misreads
            # ("120HPW") that survive the trailing-digit strip.
            if len(cleaned) < 3 or cleaned[0].isdigit():
                continue
            cleaned = RANK_SUFFIX_RE.sub(r" \1", cleaned)
            candidates.append((line.height, cleaned))
        if not candidates:
            return None
        return max(candidates)[1]

    @staticmethod
    def _read_collector_line(
        lines: list["Line"], strip_height: float
    ) -> tuple[str | None, str | None, str | None]:
        """(card_number, set_total, set_code) from the bottom strip."""
        number = total = None
        number_x = number_y = None
        number_prefix = ""
        # Tallest line first: the collector number is printed larger than
        # the copyright/flavor lines that can also contain digit patterns.
        for line in sorted(lines, key=lambda l: l.height, reverse=True):
            if line.score < MIN_NUMBER_SCORE:
                continue
            m = NUMBER_RE.search(line.text)
            if m and number is None:
                number, total = m.group(1), m.group(2)
                number_x, number_y = line.cx, line.cy
                number_prefix = line.text[: m.start()]
                # Printed set totals are never zero-padded, so a 3-digit
                # total starting with "0" is a misread "1" ("065" -> "165");
                # every 3-digit English set total starts with 1.
                if len(total) == 3 and total.startswith("0"):
                    total = "1" + total[1:]
            elif number is None:
                p = PROMO_RE.search(line.text)
                if p:
                    number = (p.group(1) + p.group(2)).upper()
                    number_x, number_y = line.cx, line.cy
        if number is None:
            return None, None, None
        # The set code is printed on the same visual line as the number,
        # in capitals — matching the raw (non-uppercased) text keeps
        # lowercase illustrator credits ("llus. miki kudo") from producing
        # tokens. Among plausible tokens, take the one nearest the number;
        # catalog validation later rejects any false positive.
        tokens: list[tuple[float, str]] = []
        for line in lines:
            if line.score < MIN_NUMBER_SCORE or abs(line.cy - number_y) > 0.3 * strip_height:
                continue
            for m in SET_CODE_RE.finditer(line.text):
                token = m.group(1)
                if token in NOT_SET_CODES or any(ch.isdigit() for ch in token):
                    continue
                tokens.append((abs(line.cx - number_x), token))
        if tokens:
            return number, total, min(tokens)[1]
        # No clean token: at low resolution the code fuses into the number
        # line ("GMEWEM199/165" = energy symbol + MEW + garbled EN + number).
        # SV-era codes are 3 letters; take the last 3 of the fused prefix
        # after stripping the language marker. A wrong guess is harmless —
        # it fails catalog validation and the scan falls through to search.
        prefix = re.sub(r"[^A-Z]", "", number_prefix)
        prefix = re.sub(r"E[NM]$", "", prefix)
        set_code = prefix[-3:] if len(prefix) >= 3 else None
        return number, total, set_code
