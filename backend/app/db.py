"""SQLite access. One local file, stdlib sqlite3, no ORM."""

import json
import sqlite3
from datetime import datetime, timezone

from .config import DB_PATH, ensure_dirs

SCHEMA = """
CREATE TABLE IF NOT EXISTS cards (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    catalog_id TEXT,
    name TEXT NOT NULL,
    set_name TEXT,
    set_code TEXT,
    card_number TEXT,
    rarity TEXT,
    price REAL,
    price_currency TEXT,
    price_fetched_at TEXT,
    scanned_at TEXT NOT NULL,
    image_path TEXT,
    confidence TEXT,
    quantity INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS cache (
    image_hash TEXT PRIMARY KEY,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL,
    price_fetched_at TEXT NOT NULL
);
"""


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    ensure_dirs()
    with get_conn() as conn:
        conn.executescript(SCHEMA)
        _migrate(conn)


def _migrate(conn: sqlite3.Connection) -> None:
    """Pre-quantity databases get the column added and duplicate rows (same
    catalog_id) collapsed into the earliest row with a summed count."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(cards)")}
    if "quantity" in cols:
        return
    conn.execute("ALTER TABLE cards ADD COLUMN quantity INTEGER NOT NULL DEFAULT 1")
    conn.execute(
        """UPDATE cards SET quantity = (
               SELECT COUNT(*) FROM cards c2 WHERE c2.catalog_id = cards.catalog_id
           )
           WHERE catalog_id IS NOT NULL AND id = (
               SELECT MIN(c3.id) FROM cards c3 WHERE c3.catalog_id = cards.catalog_id
           )"""
    )
    conn.execute(
        """DELETE FROM cards WHERE catalog_id IS NOT NULL AND id != (
               SELECT MIN(c3.id) FROM cards c3 WHERE c3.catalog_id = cards.catalog_id
           )"""
    )


def insert_card(card: dict) -> int:
    with get_conn() as conn:
        cur = conn.execute(
            """INSERT INTO cards (catalog_id, name, set_name, set_code, card_number,
                                  rarity, price, price_currency, price_fetched_at,
                                  scanned_at, image_path, confidence, quantity)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                card.get("catalog_id"),
                card["name"],
                card.get("set_name"),
                card.get("set_code"),
                card.get("card_number"),
                card.get("rarity"),
                card.get("price"),
                card.get("price_currency"),
                card.get("price_fetched_at"),
                card.get("scanned_at") or utcnow_iso(),
                card.get("image_path"),
                card.get("confidence"),
                card.get("quantity", 1),
            ),
        )
        return cur.lastrowid


# Columns a user may change from the UI. Identity/provenance columns
# (catalog_id, image_path, timestamps) stay system-managed.
EDITABLE_FIELDS = ("name", "set_name", "card_number", "rarity", "quantity", "confidence")


def update_card(row_id: int, fields: dict) -> dict:
    """Update editable columns on one row and return it. Raises KeyError
    for an unknown id. Caller validates values."""
    assert fields and all(k in EDITABLE_FIELDS for k in fields)
    with get_conn() as conn:
        clause = ", ".join(f"{k} = ?" for k in fields)
        cur = conn.execute(
            f"UPDATE cards SET {clause} WHERE id = ?", (*fields.values(), row_id)
        )
        if cur.rowcount == 0:
            raise KeyError(row_id)
        return dict(conn.execute("SELECT * FROM cards WHERE id = ?", (row_id,)).fetchone())


def delete_card(row_id: int) -> bool:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM cards WHERE id = ?", (row_id,))
        return cur.rowcount > 0


def remove_copy(row_id: int) -> dict | None:
    """Drop one copy: decrement quantity, deleting the row when the last
    copy goes. Returns the updated row, or None if the row was deleted.
    Raises KeyError for an unknown id."""
    with get_conn() as conn:
        row = conn.execute("SELECT quantity FROM cards WHERE id = ?", (row_id,)).fetchone()
        if row is None:
            raise KeyError(row_id)
        if row["quantity"] <= 1:
            conn.execute("DELETE FROM cards WHERE id = ?", (row_id,))
            return None
        conn.execute("UPDATE cards SET quantity = quantity - 1 WHERE id = ?", (row_id,))
        return dict(conn.execute("SELECT * FROM cards WHERE id = ?", (row_id,)).fetchone())


def find_card_by_catalog(catalog_id: str) -> dict | None:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM cards WHERE catalog_id = ? ORDER BY id LIMIT 1", (catalog_id,)
        ).fetchone()
        return dict(row) if row else None


def add_copy(
    row_id: int,
    price: float | None,
    price_currency: str | None,
    price_fetched_at: str | None,
) -> dict:
    """One more copy of an already-known card. Refresh the price only when a
    new one is actually available (COALESCE keeps the old value on None)."""
    with get_conn() as conn:
        conn.execute(
            """UPDATE cards SET quantity = quantity + 1,
                   price = COALESCE(?, price),
                   price_currency = COALESCE(?, price_currency),
                   price_fetched_at = COALESCE(?, price_fetched_at)
               WHERE id = ?""",
            (price, price_currency, price_fetched_at, row_id),
        )
        return dict(conn.execute("SELECT * FROM cards WHERE id = ?", (row_id,)).fetchone())


def list_cards() -> list[dict]:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM cards ORDER BY scanned_at DESC, id DESC").fetchall()
        return [dict(r) for r in rows]


def list_cards_filtered(
    set_name: str | None = None,
    rarity: str | None = None,
    price_min: float | None = None,
    price_max: float | None = None,
) -> list[dict]:
    """Same semantics as the UI filters: exact set/rarity match; a NULL price
    never passes a price bound (SQL comparison with NULL is falsy, matching
    the frontend)."""
    conds, params = [], []
    if set_name:
        conds.append("set_name = ?")
        params.append(set_name)
    if rarity:
        conds.append("rarity = ?")
        params.append(rarity)
    if price_min is not None:
        conds.append("price >= ?")
        params.append(price_min)
    if price_max is not None:
        conds.append("price <= ?")
        params.append(price_max)
    sql = "SELECT * FROM cards"
    if conds:
        sql += " WHERE " + " AND ".join(conds)
    sql += " ORDER BY scanned_at DESC, id DESC"
    with get_conn() as conn:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]


def cache_get(image_hash: str) -> dict | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM cache WHERE image_hash = ?", (image_hash,)).fetchone()
    if row is None:
        return None
    return {
        "payload": json.loads(row["payload"]),
        "created_at": row["created_at"],
        "price_fetched_at": row["price_fetched_at"],
    }


def cache_put(image_hash: str, payload: dict, price_fetched_at: str | None = None) -> None:
    now = utcnow_iso()
    with get_conn() as conn:
        conn.execute(
            """INSERT INTO cache (image_hash, payload, created_at, price_fetched_at)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(image_hash) DO UPDATE SET
                   payload = excluded.payload,
                   price_fetched_at = excluded.price_fetched_at""",
            (image_hash, json.dumps(payload), now, price_fetched_at or now),
        )
