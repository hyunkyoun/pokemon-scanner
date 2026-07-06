"""Claude implementation of CardIdentifier (Anthropic API, paid per token).

Default model is Haiku 4.5 — the extraction workload is mostly reading text
off a card, which Haiku handles well at 1/3 the price of Sonnet. Override
with CLAUDE_MODEL=claude-sonnet-5 (or --model on the eval runner).
"""

import base64
import json
import os

import anthropic

from ..config import ANTHROPIC_API_KEY_ENV, CLAUDE_MODEL
from .base import CandidateCard, CardIdentifier, RateLimitError, VisionError, VisionExtraction
from .prompts import IDENTIFY_PROMPT, PICK_INSTRUCTION

IDENTIFY_SCHEMA = {
    "type": "object",
    "properties": {
        "name": {"type": ["string", "null"]},
        "set_name": {"type": ["string", "null"]},
        "card_number": {"type": ["string", "null"]},
        "set_total": {"type": ["string", "null"]},
        "stamps": {"type": ["string", "null"]},
        "description": {"type": ["string", "null"]},
        "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
    },
    "required": ["name", "set_name", "card_number", "set_total", "stamps", "description", "confidence"],
    "additionalProperties": False,
}

PICK_SCHEMA = {
    "type": "object",
    "properties": {
        "choice": {"type": "integer"},
        "reason": {"type": "string"},
    },
    "required": ["choice", "reason"],
    "additionalProperties": False,
}


def _image_block(data: bytes, mime_type: str) -> dict:
    return {
        "type": "image",
        "source": {
            "type": "base64",
            "media_type": mime_type,
            "data": base64.standard_b64encode(data).decode("utf-8"),
        },
    }


class ClaudeCardIdentifier(CardIdentifier):
    def __init__(self, model: str = CLAUDE_MODEL):
        if not os.environ.get(ANTHROPIC_API_KEY_ENV):
            raise VisionError(
                f"{ANTHROPIC_API_KEY_ENV} is not set. Create a key at "
                f"console.anthropic.com and add it to the .env file "
                f"(or set IDENTIFIER_PROVIDER=gemini to keep using Gemini)."
            )
        self._client = anthropic.Anthropic()
        self._model = model

    def identify(self, image_bytes: bytes, mime_type: str) -> VisionExtraction:
        data = self._request_json(
            [_image_block(image_bytes, mime_type), {"type": "text", "text": IDENTIFY_PROMPT}],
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
        content: list[dict] = [
            {"type": "text", "text": "PHOTO of the card to identify:"},
            _image_block(image_bytes, mime_type),
        ]
        for i, c in enumerate(candidates, start=1):
            label = f"Candidate {i}: {c.name} - {c.set_name} #{c.card_number}"
            if c.note:
                label += f". {c.note}"
            if c.image_bytes:
                content.append({"type": "text", "text": label})
                content.append(_image_block(c.image_bytes, c.image_mime))
            else:
                content.append({"type": "text", "text": label + " (no reference image available)"})
        if hint:
            content.append(
                {"type": "text", "text": f"Earlier analysis of the photographed card noted: {hint}"}
            )
        content.append({"type": "text", "text": PICK_INSTRUCTION})

        data = self._request_json(content, PICK_SCHEMA)
        choice = data.get("choice") or 0
        if 1 <= choice <= len(candidates):
            return candidates[choice - 1].catalog_id
        return None

    def _request_json(self, content: list[dict], schema: dict) -> dict:
        try:
            resp = self._client.messages.create(
                model=self._model,
                max_tokens=4096,
                messages=[{"role": "user", "content": content}],
                output_config={"format": {"type": "json_schema", "schema": schema}},
            )
        except anthropic.AuthenticationError as e:
            raise VisionError(
                f"Anthropic API key was rejected. Check {ANTHROPIC_API_KEY_ENV} in .env."
            ) from e
        except anthropic.RateLimitError as e:
            raise RateLimitError("Claude API rate limit hit. Wait a minute and retry.") from e
        except anthropic.APIStatusError as e:
            raise VisionError(f"Claude API error {e.status_code}: {e.message}") from e
        except anthropic.APIConnectionError as e:
            raise VisionError(f"Could not reach the Claude API: {e}") from e

        if resp.stop_reason == "refusal":
            raise VisionError("Claude declined to process this image.")
        text = next((b.text for b in resp.content if b.type == "text"), None)
        if text is None:
            raise VisionError("Claude returned no text content.")
        try:
            return json.loads(text)
        except json.JSONDecodeError as e:
            raise VisionError(f"Claude returned unparseable output: {text!r:.200}") from e
