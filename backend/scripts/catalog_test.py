"""Exercise TCGdex lookup + narrowing against real cards. No API key needed.

Usage (from backend/):
    python scripts/catalog_test.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.catalog import card_fields, get_card, narrow_candidates, search_cards

# (name, card_number, set_total, expected)
# expected: a catalog id string = must resolve uniquely to it;
#           a set of ids = must narrow to exactly those (vision pick decides);
#           None = just report.
CASES = [
    ("Pikachu", "58", "102", "base1-58"),   # Base Set, heavily reprinted name
    ("Pikachu", "5", "25", "cel25-5"),      # Celebrations (official count 25)
    # Base Set Charizard vs its Celebrations Classic Collection reprint: both
    # display 4/102, so narrowing must keep BOTH and let the vision pick
    # decide by the anniversary stamp. (TCGdex migrated the reprint from
    # cel25-4A to its own set, cel25cc-CC002.)
    ("Charizard", "4", "102", {"base1-4", "cel25cc-CC002"}),
    ("Mewtwo", "10", "102", "base1-10"),
    ("Pikachu", None, None, None),          # no number: ambiguity path
]


def main() -> int:
    failures = 0
    for name, number, total, expected in CASES:
        briefs = search_cards(name)
        narrowed = narrow_candidates(briefs, name=name, card_number=number, set_total=total)
        label = f"{name} #{number or '?'}/{total or '?'}"
        ids = {b["id"] for b in narrowed}

        if isinstance(expected, set):
            ok = ids == expected
            status = "OK " if ok else "FAIL"
            print(f"[{status}] {label:24} -> candidates {sorted(ids)} (vision pick decides)")
            if not ok:
                failures += 1
        elif len(narrowed) == 1:
            detail = get_card(narrowed[0]["id"])
            fields = card_fields(detail)
            ok = expected is None or fields["catalog_id"] == expected
            status = "OK " if ok else "FAIL"
            if not ok:
                failures += 1
            print(
                f"[{status}] {label:24} -> {fields['catalog_id']:12} "
                f"{fields['set_name']} #{fields['card_number']} "
                f"({fields['rarity']}, {fields['price']} {fields['price_currency']})"
            )
        else:
            print(
                f"[AMB ] {label:24} -> {len(narrowed)} candidates "
                f"(searched {len(briefs)}) — would go to vision pick"
            )
            if expected is not None:
                failures += 1
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
