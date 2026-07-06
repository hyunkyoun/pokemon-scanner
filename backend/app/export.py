"""GET /api/export — dump the inventory as CSV or XLSX, honoring filters.

The cards table was designed export-ready: this is a straight dump, no
transformation. Filters have the same meaning as the UI's.
"""

import csv
import io
from datetime import datetime

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response

from . import db

router = APIRouter()

# (db column, spreadsheet header)
COLUMNS = [
    ("name", "Name"),
    ("set_name", "Set"),
    ("set_code", "Set Code"),
    ("card_number", "Card Number"),
    ("rarity", "Rarity"),
    ("quantity", "Quantity"),
    ("price", "Price"),
    ("price_currency", "Price Currency"),
    ("price_fetched_at", "Price Fetched At"),
    ("scanned_at", "Scanned At"),
    ("confidence", "Confidence"),
    ("catalog_id", "Catalog ID"),
]


@router.get("/api/export")
def export(
    format: str = "csv",
    set_name: str | None = None,
    rarity: str | None = None,
    price_min: float | None = None,
    price_max: float | None = None,
) -> Response:
    if format not in ("csv", "xlsx"):
        raise HTTPException(400, "format must be 'csv' or 'xlsx'")
    rows = db.list_cards_filtered(set_name, rarity, price_min, price_max)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    if format == "csv":
        return _file_response(_to_csv(rows), f"pokemon_cards_{stamp}.csv", "text/csv; charset=utf-8")
    return _file_response(
        _to_xlsx(rows),
        f"pokemon_cards_{stamp}.xlsx",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


def _file_response(content: str | bytes, filename: str, media_type: str) -> Response:
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _to_csv(rows: list[dict]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow([header for _, header in COLUMNS])
    for row in rows:
        writer.writerow([row.get(col) for col, _ in COLUMNS])
    # BOM so Excel detects UTF-8 (card names contain e.g. 'Pokémon')
    return "\ufeff" + buf.getvalue()


def _to_xlsx(rows: list[dict]) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Cards"
    ws.append([header for _, header in COLUMNS])
    for row in rows:
        ws.append([row.get(col) for col, _ in COLUMNS])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
