"""POST /api/scan and /api/scan_batch — identify + catalog + price +
cache + DB, tied together."""

import asyncio
from datetime import datetime, timedelta, timezone

import httpx
from fastapi import APIRouter, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool

from . import catalog, db
from .cardfinder import find_cards
from .config import BATCH_CONCURRENCY, IMAGES_DIR, MAX_VISUAL_CANDIDATES, PRICE_STALE_DAYS
from .identifier import (
    CandidateCard,
    CardIdentifier,
    RateLimitError,
    VisionError,
    make_identifier,
)
from .imageutil import ext_for_mime, image_hash, sniff_mime

router = APIRouter()

_identifier: CardIdentifier | None = None


def get_identifier() -> CardIdentifier:
    """Lazy singleton so the app can start (health, inventory) without a key."""
    global _identifier
    if _identifier is None:
        _identifier = make_identifier()
    return _identifier


@router.get("/api/cards")
def cards() -> list[dict]:
    return db.list_cards()


@router.patch("/api/cards/{card_id}")
def update_card(card_id: int, payload: dict) -> dict:
    """Edit a row's user-facing fields (name, set, number, rarity,
    quantity, confidence). Unknown keys are rejected so a UI bug can't
    silently corrupt system-managed columns."""
    unknown = set(payload) - set(db.EDITABLE_FIELDS)
    if unknown:
        raise HTTPException(422, f"Not editable: {', '.join(sorted(unknown))}")
    if not payload:
        raise HTTPException(422, "No fields to update.")
    if "name" in payload and not (isinstance(payload["name"], str) and payload["name"].strip()):
        raise HTTPException(422, "name must be a non-empty string.")
    if "quantity" in payload:
        if not isinstance(payload["quantity"], int) or payload["quantity"] < 1:
            raise HTTPException(422, "quantity must be an integer >= 1.")
    if "confidence" in payload and payload["confidence"] not in ("high", "medium", "low", None):
        raise HTTPException(422, "confidence must be high, medium, or low.")
    # Strip strings; blank optional fields become NULL (name is already
    # validated non-empty above).
    fields = {
        k: ((v.strip() or None) if isinstance(v, str) else v) for k, v in payload.items()
    }
    try:
        return db.update_card(card_id, fields)
    except KeyError:
        raise HTTPException(404, f"No card with id {card_id}.") from None


@router.delete("/api/cards/{card_id}")
def delete_card(card_id: int) -> dict:
    if not db.delete_card(card_id):
        raise HTTPException(404, f"No card with id {card_id}.")
    return {"deleted": card_id}


@router.post("/api/cards/{card_id}/remove_copy")
def remove_copy(card_id: int) -> dict:
    try:
        row = db.remove_copy(card_id)
    except KeyError:
        raise HTTPException(404, f"No card with id {card_id}.") from None
    return row if row is not None else {"deleted": card_id}


@router.post("/api/scan")
async def scan(file: UploadFile) -> dict:
    """One photo, one card. The blocking resolve work (vision API, catalog
    HTTP, OCR) runs in a worker thread so the event loop stays free."""
    data = await file.read()
    if not data:
        raise HTTPException(400, "Empty upload.")
    mime = sniff_mime(data, fallback=file.content_type or "image/jpeg")
    h = image_hash(data)

    cached = db.cache_get(h)
    if cached is not None:
        payload = await run_in_threadpool(_refresh_price_if_stale, h, cached)
        return _record_scan(payload, data, mime, h, from_cache=True)

    payload = await run_in_threadpool(resolve_image, data, mime)
    db.cache_put(h, payload, price_fetched_at=db.utcnow_iso())
    return _record_scan(payload, data, mime, h, from_cache=False)


@router.post("/api/scan_batch")
async def scan_batch(file: UploadFile) -> dict:
    """One photo, any number of laid-out cards: detect and crop each card,
    resolve the crops concurrently, then persist sequentially (so two crops
    of the same print become one row with quantity 2, never a race).

    Response: {"detected": N, "cards": [row-or-error, ...]} in reading
    order. A crop that fails (unreadable, no catalog match) contributes an
    {"error", "status"} entry without failing the others."""
    data = await file.read()
    if not data:
        raise HTTPException(400, "Empty upload.")
    crops = await run_in_threadpool(find_cards, data)

    sem = asyncio.Semaphore(BATCH_CONCURRENCY)

    async def resolve_crop(crop: bytes) -> tuple[dict, str, str, bool]:
        mime = sniff_mime(crop, fallback="image/jpeg")
        h = image_hash(crop)
        cached = db.cache_get(h)
        async with sem:
            if cached is not None:
                payload = await run_in_threadpool(_refresh_price_if_stale, h, cached)
                return payload, mime, h, True
            payload = await run_in_threadpool(resolve_image, crop, mime)
        db.cache_put(h, payload, price_fetched_at=db.utcnow_iso())
        return payload, mime, h, False

    results = await asyncio.gather(
        *(resolve_crop(c) for c in crops), return_exceptions=True
    )

    cards: list[dict] = []
    for crop, result in zip(crops, results):
        if isinstance(result, HTTPException):
            cards.append({"error": result.detail, "status": result.status_code})
        elif isinstance(result, BaseException):
            raise result  # a bug, not a per-card failure — surface it
        else:
            payload, mime, h, from_cache = result
            cards.append(_record_scan(payload, crop, mime, h, from_cache=from_cache))
    return {"detected": len(crops), "cards": cards}


def resolve_image(data: bytes, mime: str, identifier: CardIdentifier | None = None) -> dict:
    """The cache-miss path: vision extract -> catalog narrow -> resolve print.
    Pure with respect to the DB and cache — the eval harness calls this with
    its own identifier; the scan endpoint wraps it with cache + persistence."""
    try:
        if identifier is None:
            identifier = get_identifier()
        extraction = identifier.identify(data, mime)
    except RateLimitError as e:
        raise HTTPException(429, str(e)) from e
    except VisionError as e:
        raise HTTPException(502, str(e)) from e

    _split_card_number(extraction)

    # Deterministic fast path: a printed set code + collector number names
    # exactly one catalog card — no search, no narrowing, no vision pick.
    payload = _resolve_by_set_code(extraction)
    if payload is not None:
        return payload

    if not extraction.name:
        raise HTTPException(422, "Could not read a card name from this image. Try a clearer photo.")

    try:
        briefs = catalog.search_cards(extraction.name)
    except catalog.CatalogError as e:
        raise HTTPException(502, str(e)) from e
    if not briefs:
        raise HTTPException(
            404, f'No catalog match for "{extraction.name}". The name may have been misread.'
        )

    narrowed = catalog.narrow_candidates(
        briefs,
        name=extraction.name,
        card_number=extraction.card_number,
        set_total=extraction.set_total,
        set_name=extraction.set_name,
    )

    chosen_id, confidence = _choose_print(narrowed, extraction, data, mime, identifier)

    try:
        detail = catalog.get_card(chosen_id)
    except catalog.CatalogError as e:
        raise HTTPException(502, str(e)) from e

    payload = catalog.card_fields(detail)
    payload["confidence"] = confidence
    return payload


def _resolve_by_set_code(extraction) -> dict | None:
    """Exact lookup from a printed set abbreviation ("SVI") + collector
    number. Returns None (fall through to name search) when the code or
    number doesn't resolve, or when the resolved card's name contradicts
    the name that was read — a guard against a misread set code."""
    if not (extraction.set_code and extraction.card_number):
        return None
    try:
        set_id = catalog.set_id_for_abbreviation(extraction.set_code)
        if set_id is None:
            return None
        detail = catalog.card_by_set_number(set_id, extraction.card_number)
    except catalog.CatalogError:
        return None  # catalog hiccup: the normal path retries the network anyway
    if detail is None:
        return None
    if extraction.name and not _names_agree(extraction.name, detail.get("name") or ""):
        return None
    payload = catalog.card_fields(detail)
    payload["confidence"] = "high"
    return payload


def _names_agree(read: str, catalog_name: str) -> bool:
    from difflib import SequenceMatcher

    ratio = SequenceMatcher(None, read.casefold(), catalog_name.casefold()).ratio()
    return ratio >= 0.6


def _mentions_anniversary_stamp(extraction) -> bool:
    """True for Classic-Collection-style commemorative stamps. Checks the
    structured stamps field AND the free-text description — the model
    sometimes reports the stamp only in prose (eval finding, 2026-07-05).
    Deliberately NOT true for '1st Edition' stamps: a 1st Edition is the
    same catalog card as the original print, not a reissue."""
    text = " ".join(filter(None, [extraction.stamps, extraction.description])).lower()
    if not text:
        return False
    return "anniversary" in text or ("stamp" in text and "25" in text)


def _choose_print(narrowed, extraction, data, mime, identifier) -> tuple[str, str]:
    """Return (catalog_id, confidence). Unique number match = high; a vision
    pick = medium; anything forced or truncated = low."""
    if len(narrowed) == 1:
        confidence = "high" if extraction.card_number else extraction.confidence
        return narrowed[0]["id"], confidence

    truncated = len(narrowed) > MAX_VISUAL_CANDIDATES
    shortlist = narrowed[:MAX_VISUAL_CANDIDATES]

    # Deterministic shortcut: if the photo bears an anniversary-style stamp
    # and exactly one candidate is a stamped reissue, that's the match. The
    # vision pick can't settle this (reissues often have no reference image
    # and otherwise look identical to the original).
    stamped = [b for b in shortlist if catalog.is_stamped_reissue(b)]
    if _mentions_anniversary_stamp(extraction) and len(stamped) == 1:
        return stamped[0]["id"], "medium"
    candidates = [_to_candidate(b) for b in shortlist]
    # The stamp observation is the deciding signal for anniversary reprints;
    # fall back to the free-text description, which often catches what the
    # structured stamps field missed.
    hint = extraction.stamps or extraction.description
    try:
        picked = identifier.pick_print(data, mime, candidates, hint=hint)
    except RateLimitError as e:
        raise HTTPException(429, str(e)) from e
    except VisionError as e:
        raise HTTPException(502, str(e)) from e

    if picked is None:
        return shortlist[0]["id"], "low"
    return picked, ("low" if truncated else "medium")


def _split_card_number(extraction) -> None:
    """The model sometimes returns "4/102" as the card_number despite the
    prompt; split it so narrowing gets clean values."""
    num = extraction.card_number
    if num and "/" in num:
        number, _, total = num.partition("/")
        extraction.card_number = number.strip()
        if not extraction.set_total and total.strip():
            extraction.set_total = total.strip()


def _to_candidate(brief: dict) -> CandidateCard:
    url = catalog.candidate_image_url(brief)
    image_bytes = None
    if url:
        try:
            resp = httpx.get(url, timeout=20)
            resp.raise_for_status()
            image_bytes = resp.content
        except httpx.HTTPError:
            pass  # candidate stays usable, just without a reference image
    set_name = catalog.set_info_of(brief).get("name") or catalog.set_id_of(brief)
    note = None
    if catalog.is_stamped_reissue(brief):
        note = (
            f"This is a stamped reissue included in '{set_name}': it looks identical "
            f"to the original card except it bears that set's commemorative stamp "
            f"(e.g. a gold anniversary emblem over/beside the artwork)."
        )
    return CandidateCard(
        catalog_id=brief["id"],
        name=brief["name"],
        set_name=set_name,
        card_number=brief.get("localId") or "?",
        image_bytes=image_bytes,
        note=note,
    )


def _refresh_price_if_stale(h: str, cached: dict) -> dict:
    """Identity never goes stale; prices older than PRICE_STALE_DAYS do."""
    payload = cached["payload"]
    fetched_at = datetime.fromisoformat(cached["price_fetched_at"])
    if datetime.now(timezone.utc) - fetched_at <= timedelta(days=PRICE_STALE_DAYS):
        return payload
    try:
        detail = catalog.get_card(payload["catalog_id"])
        price, currency = catalog.extract_price(detail)
        payload["price"], payload["price_currency"] = price, currency
    except catalog.CatalogError:
        return payload  # keep the stale price rather than failing the scan
    db.cache_put(h, payload, price_fetched_at=db.utcnow_iso())
    return payload


def _record_scan(payload: dict, data: bytes, mime: str, h: str, from_cache: bool) -> dict:
    image_path = IMAGES_DIR / f"{h}{ext_for_mime(mime)}"
    if not image_path.exists():
        image_path.write_bytes(data)

    # Scanning another copy of a known print bumps its quantity instead of
    # adding a duplicate row.
    catalog_id = payload.get("catalog_id")
    existing = db.find_card_by_catalog(catalog_id) if catalog_id else None
    if existing:
        price = payload.get("price")
        row = db.add_copy(
            existing["id"],
            price,
            payload.get("price_currency"),
            db.utcnow_iso() if price is not None else None,
        )
        return {**row, "image_url": payload.get("image_url"), "cached": from_cache}

    now = db.utcnow_iso()
    row = {
        **payload,
        "price_fetched_at": now,
        "scanned_at": now,
        "image_path": str(image_path.relative_to(IMAGES_DIR.parent)),
        "quantity": 1,
    }
    row_id = db.insert_card(row)
    return {"id": row_id, **row, "cached": from_cache}
