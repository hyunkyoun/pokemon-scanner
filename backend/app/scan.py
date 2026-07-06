"""POST /api/scan — vision + catalog + price + cache + DB, tied together."""

from datetime import datetime, timedelta, timezone

import httpx
from fastapi import APIRouter, HTTPException, UploadFile

from . import catalog, db
from .config import IMAGES_DIR, MAX_VISUAL_CANDIDATES, PRICE_STALE_DAYS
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
    data = await file.read()
    if not data:
        raise HTTPException(400, "Empty upload.")
    mime = sniff_mime(data, fallback=file.content_type or "image/jpeg")
    h = image_hash(data)

    cached = db.cache_get(h)
    if cached is not None:
        payload = _refresh_price_if_stale(h, cached)
        return _record_scan(payload, data, mime, h, from_cache=True)

    payload = resolve_image(data, mime)
    db.cache_put(h, payload, price_fetched_at=db.utcnow_iso())
    return _record_scan(payload, data, mime, h, from_cache=False)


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

    if not extraction.name:
        raise HTTPException(422, "Could not read a card name from this image. Try a clearer photo.")
    _split_card_number(extraction)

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
    stamped = [b for b in shortlist if catalog.is_reprint_numbered(b["localId"])]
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
    if catalog.is_reprint_numbered(brief.get("localId") or ""):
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
