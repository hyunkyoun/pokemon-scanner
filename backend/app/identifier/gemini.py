"""Gemini implementation of CardIdentifier. Free-tier Flash model only."""

import json
import os

from google import genai
from google.genai import errors, types

from ..config import GEMINI_API_KEY_ENV, GEMINI_MODEL
from .base import CandidateCard, CardIdentifier, RateLimitError, VisionError, VisionExtraction
from .prompts import IDENTIFY_PROMPT, PICK_INSTRUCTION

IDENTIFY_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "name": {"type": "STRING", "nullable": True},
        "set_name": {"type": "STRING", "nullable": True},
        "card_number": {"type": "STRING", "nullable": True},
        "set_total": {"type": "STRING", "nullable": True},
        "stamps": {"type": "STRING", "nullable": True},
        "description": {"type": "STRING", "nullable": True},
        "confidence": {"type": "STRING", "enum": ["high", "medium", "low"]},
    },
    "required": ["confidence"],
}

PICK_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "choice": {"type": "INTEGER"},
        "reason": {"type": "STRING"},
    },
    "required": ["choice"],
}


class GeminiCardIdentifier(CardIdentifier):
    def __init__(self, model: str = GEMINI_MODEL):
        api_key = os.environ.get(GEMINI_API_KEY_ENV)
        if not api_key:
            raise VisionError(
                f"{GEMINI_API_KEY_ENV} is not set. Get a free key from Google AI Studio "
                f"and set the environment variable."
            )
        self._client = genai.Client(api_key=api_key)
        self._model = model

    def identify(self, image_bytes: bytes, mime_type: str) -> VisionExtraction:
        data = self._generate_json(
            [types.Part.from_bytes(data=image_bytes, mime_type=mime_type), IDENTIFY_PROMPT],
            IDENTIFY_SCHEMA,
        )
        return VisionExtraction(
            name=data.get("name"),
            set_name=data.get("set_name"),
            card_number=data.get("card_number"),
            set_total=data.get("set_total"),
            stamps=data.get("stamps"),
            description=data.get("description"),
            confidence=data.get("confidence") or "low",
        )

    def pick_print(
        self,
        image_bytes: bytes,
        mime_type: str,
        candidates: list[CandidateCard],
        hint: str | None = None,
    ) -> str | None:
        parts: list = [
            "PHOTO of the card to identify:",
            types.Part.from_bytes(data=image_bytes, mime_type=mime_type),
        ]
        for i, c in enumerate(candidates, start=1):
            label = f"Candidate {i}: {c.name} - {c.set_name} #{c.card_number}"
            if c.note:
                label += f". {c.note}"
            if c.image_bytes:
                parts.append(label)
                parts.append(types.Part.from_bytes(data=c.image_bytes, mime_type=c.image_mime))
            else:
                parts.append(label + " (no reference image available)")
        if hint:
            parts.append(f"Earlier analysis of the photographed card noted: {hint}")
        parts.append(PICK_INSTRUCTION)
        data = self._generate_json(parts, PICK_SCHEMA)
        choice = data.get("choice") or 0
        if 1 <= choice <= len(candidates):
            return candidates[choice - 1].catalog_id
        return None

    def _generate_json(self, contents: list, schema: dict) -> dict:
        try:
            resp = self._client.models.generate_content(
                model=self._model,
                contents=contents,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=schema,
                ),
            )
        except errors.APIError as e:
            if e.code == 429:
                raise RateLimitError(
                    "Gemini free-tier rate limit hit. Wait a minute and retry."
                ) from e
            raise VisionError(f"Gemini API error {e.code}: {e.message}") from e
        try:
            return json.loads(resp.text)
        except (json.JSONDecodeError, TypeError) as e:
            raise VisionError(f"Gemini returned unparseable output: {resp.text!r:.200}") from e
