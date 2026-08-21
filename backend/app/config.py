"""Paths and environment configuration. All tunables live here."""

import os
from pathlib import Path

from dotenv import load_dotenv

# Project root = pokemon_scanner/ (two levels up from this file)
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent

# Real environment variables win over .env (load_dotenv never overrides).
load_dotenv(PROJECT_ROOT / ".env")

DATA_DIR = Path(os.environ.get("SCANNER_DATA_DIR", PROJECT_ROOT / "data"))
DB_PATH = DATA_DIR / "scanner.db"
IMAGES_DIR = DATA_DIR / "images"

# Which identifier the app uses: "hybrid" (OCR first, vision fallback),
# "ocr" (deterministic only, no API key), "claude", or "gemini".
IDENTIFIER_PROVIDER = os.environ.get("IDENTIFIER_PROVIDER", "hybrid")
# Vision provider the hybrid identifier falls back to: "claude" or "gemini".
OCR_FALLBACK_PROVIDER = os.environ.get("OCR_FALLBACK_PROVIDER", "claude")

GEMINI_API_KEY_ENV = "GEMINI_API_KEY"
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")

ANTHROPIC_API_KEY_ENV = "ANTHROPIC_API_KEY"
# Haiku reads card text well at 1/3 the price; use claude-sonnet-5 if the
# eval shows Haiku missing.
CLAUDE_MODEL = os.environ.get("CLAUDE_MODEL", "claude-haiku-4-5")

# Cached prices older than this are re-fetched on a cache hit.
PRICE_STALE_DAYS = int(os.environ.get("PRICE_STALE_DAYS", "7"))

# Max candidate prints to send back to the vision model for disambiguation.
MAX_VISUAL_CANDIDATES = 6

# How many cards a batch scan resolves at once. Bounded mainly by vision
# API rate limits; the catalog and OCR could go wider.
BATCH_CONCURRENCY = int(os.environ.get("BATCH_CONCURRENCY", "4"))


def ensure_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    IMAGES_DIR.mkdir(parents=True, exist_ok=True)
