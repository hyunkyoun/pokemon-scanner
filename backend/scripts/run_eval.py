"""Evaluation harness: measure top-1 identification accuracy and latency
against a hand-labeled ground-truth set.

Runs the production resolve path (vision -> catalog -> narrow -> pick) for
every labeled image. Deliberately bypasses the scan cache (cached answers
would fake the numbers) and never writes to the inventory DB.

Usage (from backend/):
    python scripts/run_eval.py                       # eval/labels.csv, gemini
    python scripts/run_eval.py --model gemini-2.5-flash-lite
    python scripts/run_eval.py --labels path\\to\\labels.csv --sleep 6

Each image costs 1-2 vision API calls per run. The default --sleep paces
requests to stay under free-tier per-minute limits.
"""

import argparse
import csv
import json
import statistics
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi import HTTPException

from app.config import IDENTIFIER_PROVIDER, PROJECT_ROOT
from app.identifier import CandidateCard, CardIdentifier, VisionExtraction, make_identifier
from app.imageutil import sniff_mime
from app.scan import resolve_image


class CountingIdentifier(CardIdentifier):
    """Wraps any provider to count API calls. Provider-agnostic."""

    def __init__(self, inner: CardIdentifier):
        self.inner = inner
        self.identify_calls = 0
        self.pick_calls = 0

    def identify(self, image_bytes: bytes, mime_type: str) -> VisionExtraction:
        self.identify_calls += 1
        return self.inner.identify(image_bytes, mime_type)

    def pick_print(
        self,
        image_bytes: bytes,
        mime_type: str,
        candidates: list[CandidateCard],
        hint: str | None = None,
    ) -> str | None:
        self.pick_calls += 1
        return self.inner.pick_print(image_bytes, mime_type, candidates, hint)


PROVIDERS = ("claude", "gemini", "ocr", "hybrid")

# HTTP statuses worth retrying: rate limit, and upstream 5xx (transient
# Gemini "high demand" errors surface as 502 here). Free-tier RPM windows
# need a full minute to clear.
RETRYABLE = {429: 60, 502: 15}
MAX_ATTEMPTS = 4


def load_labels(labels_path: Path) -> list[dict]:
    with open(labels_path, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        raise SystemExit(f"No rows in {labels_path}")
    return rows


def degrade(data: bytes, scale: float) -> bytes:
    """Downscale an image to simulate a lower-resolution camera (e.g. a
    small card in a glasses photo). JPEG re-encode matches what a real
    capture pipeline produces."""
    import cv2
    import numpy as np

    img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        return data
    small = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 90])
    return buf.tobytes() if ok else data


def run_one(
    image_path: Path, identifier: CardIdentifier, scale: float | None = None
) -> tuple[dict | None, str | None, float]:
    """Returns (payload, error, seconds). Retries transient failures."""
    data = image_path.read_bytes()
    if scale is not None:
        data = degrade(data, scale)
    mime = sniff_mime(data)
    for attempt in range(1, MAX_ATTEMPTS + 1):
        start = time.perf_counter()
        try:
            payload = resolve_image(data, mime, identifier=identifier)
            return payload, None, time.perf_counter() - start
        except HTTPException as e:
            elapsed = time.perf_counter() - start
            wait = RETRYABLE.get(e.status_code)
            if wait is None or attempt == MAX_ATTEMPTS:
                return None, f"HTTP {e.status_code}: {e.detail}", elapsed
            cause = str(e.detail)[:90]
            print(f"    transient {e.status_code} [{cause}] retrying in {wait}s ({attempt}/{MAX_ATTEMPTS})")
            time.sleep(wait)
    raise AssertionError("unreachable")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--labels", default=str(PROJECT_ROOT / "eval" / "labels.csv"))
    parser.add_argument("--provider", default=IDENTIFIER_PROVIDER, choices=PROVIDERS)
    parser.add_argument("--model", default=None, help="override the provider's default model")
    parser.add_argument("--sleep", type=float, default=4.0, help="seconds between images")
    parser.add_argument(
        "--degrade",
        type=float,
        default=None,
        metavar="SCALE",
        help="downscale images to this fraction (0-1] before identifying, "
        "to test resolution robustness (e.g. 0.4)",
    )
    args = parser.parse_args()
    if args.degrade is not None and not 0 < args.degrade <= 1:
        parser.error("--degrade must be in (0, 1]")

    labels_path = Path(args.labels).resolve()
    images_dir = labels_path.parent / "images"
    labels = load_labels(labels_path)

    inner = make_identifier(args.provider, args.model)
    identifier = CountingIdentifier(inner)
    model_name = getattr(inner, "_model", "?")

    degrade_note = f", degraded to {args.degrade:g}x" if args.degrade is not None else ""
    print(f"== Eval: {args.provider} ({model_name}) — {len(labels)} images{degrade_note} ==")
    records = []
    for i, row in enumerate(labels):
        image_path = images_dir / row["image"]
        if not image_path.is_file():
            print(f"[SKIP] {row['image']:32} file not found")
            records.append({**row, "outcome": "skip", "error": "file not found"})
            continue

        payload, error, seconds = run_one(image_path, identifier, scale=args.degrade)
        predicted = payload.get("catalog_id") if payload else None
        expected = row["expected_id"]

        if error is not None:
            outcome, extra = "error", error
        elif predicted == expected:
            outcome, extra = "ok", f"conf={payload.get('confidence')}"
        else:
            outcome, extra = "miss", f"got {predicted} ({payload.get('set_name')} #{payload.get('card_number')}), conf={payload.get('confidence')}"
        tag = {"ok": "OK  ", "miss": "MISS", "error": "ERR "}[outcome]
        print(f"[{tag}] {row['image']:32} {expected:12} {seconds:5.1f}s  {extra}")

        records.append(
            {**row, "outcome": outcome, "predicted_id": predicted, "seconds": round(seconds, 2),
             "confidence": payload.get("confidence") if payload else None, "error": error}
        )
        if i < len(labels) - 1:
            time.sleep(args.sleep)

    completed = [r for r in records if r["outcome"] in ("ok", "miss")]
    errors = [r for r in records if r["outcome"] == "error"]
    hits = [r for r in completed if r["outcome"] == "ok"]
    times = [r["seconds"] for r in completed if r.get("seconds")]

    print()
    print(f"Completed      : {len(completed)}/{len(completed) + len(errors)}"
          + (f" ({len(errors)} API errors — not counted against accuracy)" if errors else ""))
    if completed:
        print(f"Top-1 accuracy : {len(hits)}/{len(completed)} ({100 * len(hits) / len(completed):.1f}%) over completed identifications")
    if times:
        p95 = sorted(times)[min(int(0.95 * len(times)), len(times) - 1)]
        print(
            f"Latency        : mean {statistics.mean(times):.1f}s, "
            f"median {statistics.median(times):.1f}s, p95 {p95:.1f}s"
        )
    print(f"API calls      : {identifier.identify_calls + identifier.pick_calls} "
          f"(identify={identifier.identify_calls}, pick={identifier.pick_calls})")

    misses = [r for r in completed if r["outcome"] == "miss"]
    if misses:
        print("\nMisses:")
        for r in misses:
            print(f"  {r['image']}: expected {r['expected_id']} ({r['name']}, {r['set_name']} #{r['card_number']}) -> {r.get('predicted_id')}")
    if errors:
        print("\nAPI errors (re-run these when quota/demand recovers):")
        for r in errors:
            print(f"  {r['image']}: {r.get('error')}")

    results_dir = labels_path.parent / "results"
    results_dir.mkdir(exist_ok=True)
    suffix = f"_deg{args.degrade:g}" if args.degrade is not None else ""
    out = results_dir / f"eval_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{args.provider}{suffix}.json"
    out.write_text(
        json.dumps(
            {
                "provider": args.provider,
                "model": model_name,
                "degrade": args.degrade,
                "labels": str(labels_path),
                "accuracy_over_completed": len(hits) / len(completed) if completed else None,
                "completed": len(completed),
                "api_errors": len(errors),
                "api_calls": {"identify": identifier.identify_calls, "pick": identifier.pick_calls},
                "records": records,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"\nSaved {out}")
    return 0 if not misses and not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
