"""TCGdex catalog client + print-resolution logic.

TCGdex is keyless and free. Search briefs look like
{id, localId, name, image?}; the set id is the card id's prefix
("base1-58" -> "base1"). The sets index provides set names and official
card counts, so most narrowing needs no per-card fetches.
"""

import re

import httpx

API = "https://api.tcgdex.net/v2/en"


class CatalogError(Exception):
    """TCGdex call failed. Message is safe to surface to the UI."""


_sets_index: dict[str, dict] | None = None


def _get_json(url: str, params: dict | None = None):
    try:
        resp = httpx.get(url, params=params, timeout=20)
        resp.raise_for_status()
        return resp.json()
    except httpx.HTTPError as e:
        raise CatalogError(f"TCGdex request failed ({url}): {e}") from e


def sets_index() -> dict[str, dict]:
    """set_id -> {name, official, total}. Fetched once per process."""
    global _sets_index
    if _sets_index is None:
        sets = _get_json(f"{API}/sets")
        _sets_index = {
            s["id"]: {
                "name": s.get("name"),
                "official": (s.get("cardCount") or {}).get("official"),
                "total": (s.get("cardCount") or {}).get("total"),
            }
            for s in sets
        }
    return _sets_index


def search_cards(name: str) -> list[dict]:
    """Laxist (substring, case-insensitive) name search."""
    return _get_json(f"{API}/cards", params={"name": name})


def get_card(card_id: str) -> dict:
    return _get_json(f"{API}/cards/{card_id}")


_abbreviation_cache: dict[str, str | None] = {}


def set_id_for_abbreviation(code: str) -> str | None:
    """Resolve a printed set abbreviation ("SVI") to a TCGdex set id
    ("sv01"). Modern cards (Scarlet & Violet era on) print these; TCGdex
    filters server-side on abbreviation.official."""
    code = code.strip().upper()
    if code not in _abbreviation_cache:
        matches = _get_json(f"{API}/sets", params={"abbreviation.official": code})
        _abbreviation_cache[code] = matches[0]["id"] if len(matches) == 1 else None
    return _abbreviation_cache[code]


def card_by_set_number(set_id: str, local_id: str) -> dict | None:
    """Exact card detail from set id + collector number, or None if that
    number doesn't exist in the set (e.g. a misread digit)."""
    try:
        return _get_json(f"{API}/sets/{set_id}/{local_id.lstrip('0') or '0'}")
    except CatalogError:
        return None


def set_id_of(brief: dict) -> str:
    return brief["id"].rsplit("-", 1)[0]


def set_info_of(brief: dict) -> dict:
    return sets_index().get(set_id_of(brief), {})


def candidate_image_url(brief: dict, quality: str = "low") -> str | None:
    base = brief.get("image")
    return f"{base}/{quality}.webp" if base else None


def _norm_number(s: str) -> str:
    s = s.strip().casefold()
    return s.lstrip("0") or "0"


# Some variant cards get a letter suffix on localId ("54a") while showing
# the base collector number ("54/122") — the printed number is the numeric
# prefix, and the printed total may refer to a different card pool, so the
# set-count comparison is invalid for them.
_REPRINT_SUFFIX = re.compile(r"^(\d+)[a-z]+$")


def _display_number(local_id: str) -> str:
    m = _REPRINT_SUFFIX.match(local_id.strip().casefold())
    return _norm_number(m.group(1)) if m else _norm_number(local_id)


def is_reprint_numbered(local_id: str) -> bool:
    return _REPRINT_SUFFIX.match(local_id.strip().casefold()) is not None


def is_stamped_reissue(brief: dict) -> bool:
    """Celebrations Classic Collection reprints: cataloged as their own set
    (localId "CC002") but PRINTED with the original card's number ("4/102"),
    distinguishable in the photo only by the gold anniversary stamp. TCGdex
    used to encode these as "4A" in cel25 (the old is_reprint_numbered
    scheme); since the migration to a dedicated set, the set is the key."""
    return "classic collection" in (set_info_of(brief).get("name") or "").casefold()


def narrow_candidates(
    briefs: list[dict],
    name: str | None = None,
    card_number: str | None = None,
    set_total: str | None = None,
    set_name: str | None = None,
) -> list[dict]:
    """Apply each available filter, but never let a filter empty the list —
    a misread field should degrade to more candidates, not zero."""

    def apply(current: list[dict], pred) -> list[dict]:
        filtered = [b for b in current if pred(b)]
        return filtered or current

    out = briefs
    if name:
        out = apply(out, lambda b: b["name"].casefold() == name.casefold())
    if card_number:
        # Stamped reissues keep their ORIGINAL printed number, which is not
        # recoverable from their localId — never let the number filter drop
        # them, or the original print wins unchallenged.
        out = apply(
            out,
            lambda b: _display_number(b["localId"]) == _norm_number(card_number)
            or is_stamped_reissue(b),
        )
    if set_total:
        out = apply(
            out,
            lambda b: is_reprint_numbered(b["localId"])
            or is_stamped_reissue(b)
            or str(set_info_of(b).get("official")) == _norm_number(set_total),
        )
    if set_name:
        out = apply(out, lambda b: set_name.casefold() in (set_info_of(b).get("name") or "").casefold())
    return out


def extract_price(detail: dict) -> tuple[float | None, str | None]:
    """Prefer TCGPlayer market price (USD); fall back to Cardmarket (EUR)."""
    pricing = detail.get("pricing") or {}
    tp = pricing.get("tcgplayer") or {}
    for variant in ("normal", "holofoil", "reverseHolofoil", "1stEditionNormal", "1stEditionHolofoil"):
        v = tp.get(variant)
        if isinstance(v, dict) and v.get("marketPrice") is not None:
            return v["marketPrice"], tp.get("unit", "USD")
    cm = pricing.get("cardmarket") or {}
    for key in ("trend", "avg", "avg7", "avg30"):
        if cm.get(key) is not None:
            return cm[key], cm.get("unit", "EUR")
    return None, None


def card_fields(detail: dict) -> dict:
    """Flatten a TCGdex card detail into our cards-table columns."""
    price, currency = extract_price(detail)
    set_ = detail.get("set") or {}
    return {
        "catalog_id": detail["id"],
        "name": detail["name"],
        "set_name": set_.get("name"),
        "set_code": set_.get("id"),
        "card_number": detail.get("localId"),
        "rarity": detail.get("rarity"),
        "price": price,
        "price_currency": currency,
        # Not a DB column; rides along in the scan response / cache payload so
        # the UI can show the matched print for eyeball verification.
        "image_url": f"{detail['image']}/low.webp" if detail.get("image") else None,
    }
