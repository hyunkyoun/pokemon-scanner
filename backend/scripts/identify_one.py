"""Feed one local card image to the identifier and print what it read.

Usage (from backend/, venv active or via .venv\\Scripts\\python.exe):
    python scripts/identify_one.py path\\to\\card.jpg [provider]

Uses the configured IDENTIFIER_PROVIDER (hybrid|ocr|claude|gemini) unless
overridden. "ocr" needs no API key — handy for testing camera photos.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.identifier import VisionError, make_identifier
from app.imageutil import sniff_mime


def main() -> int:
    if len(sys.argv) not in (2, 3):
        print(__doc__)
        return 2
    path = Path(sys.argv[1])
    if not path.is_file():
        print(f"No such file: {path}")
        return 2
    provider = sys.argv[2] if len(sys.argv) == 3 else None

    data = path.read_bytes()
    mime = sniff_mime(data)
    print(f"Image: {path}  ({len(data)} bytes, {mime})")

    try:
        identifier = make_identifier(provider)
        result = identifier.identify(data, mime)
    except VisionError as e:
        print(f"FAILED: {e}")
        return 1

    print("Extracted fields:")
    print(f"  name        : {result.name}")
    print(f"  set_name    : {result.set_name}")
    print(f"  card_number : {result.card_number}")
    print(f"  set_total   : {result.set_total}")
    print(f"  set_code    : {result.set_code}")
    print(f"  stamps      : {result.stamps}")
    print(f"  confidence  : {result.confidence}")
    print(f"  description : {result.description}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
