# Pokemon Card Scanner

Personal tool: upload a photo of a Pokemon card (or a whole spread of them),
identify the exact print with local OCR + the TCGdex catalog — falling back
to a vision model (Claude or Gemini) only when text alone can't decide —
attach a market price, and keep everything in a local SQLite inventory with
a filterable web UI.

## Setup

### 1. Identifier provider

`IDENTIFIER_PROVIDER` in `.env` selects how cards are identified:

- **`hybrid`** (default) — local OCR first, vision fallback. Modern cards
  (Scarlet & Violet era, 2023+) print a set code ("SVI", "MEW") that
  resolves deterministically for $0 and ~2s; the vision provider is only
  called when OCR can't read a name or several prints need telling apart
  by artwork/stamps. Needs a vision key only for those fallback cases.
- **`ocr`** — deterministic only, **no API key needed**. Ambiguous prints
  (e.g. a stamped anniversary reprint vs. the original) come back flagged
  `low` confidence instead of resolved.
- **`claude`** — Anthropic API for everything, pay-as-you-go (no free tier;
  fund a key at [console.anthropic.com](https://console.anthropic.com)).
  Default model is `claude-haiku-4-5` (≈$0.003–0.015 per new scan); set
  `CLAUDE_MODEL=claude-sonnet-5` for the stronger, ~3× pricier model.
- **`gemini`** — Google AI Studio free tier
  ([key here](https://aistudio.google.com/apikey)), `gemini-2.5-flash` by
  default. Free but rate-limited; 429/503 errors surface in the UI — retry.

Put any keys in a `.env` file in the project root:

```
IDENTIFIER_PROVIDER=hybrid
OCR_FALLBACK_PROVIDER=claude  # which vision provider hybrid falls back to
ANTHROPIC_API_KEY=sk-ant-...
GEMINI_API_KEY=...            # only needed for the gemini provider/fallback
```

(Real environment variables also work and take precedence over `.env`.) The
`.env` file is gitignored — keys are never committed. Repeat scans of the
same image hit the local cache and cost nothing on any provider.

### 2. Backend (Python 3.12+)

```powershell
cd backend
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
```

### 3. Frontend (Node 20+)

```powershell
cd frontend
npm install
```

## Running

Two terminals:

```powershell
# terminal 1 — backend on http://127.0.0.1:8000
cd backend
.venv\Scripts\python -m uvicorn app.main:app --port 8000

# terminal 2 — frontend on http://localhost:5173
cd frontend
npm run dev
```

Open http://localhost:5173, click **Scan a card**, pick an image.

## Scanning from a phone (or the glasses companion app)

By default the backend only listens on localhost. To reach it from another
device on your Wi-Fi (phone upload, iOS Shortcut, or the glasses app):

```powershell
# one-time firewall rule (admin PowerShell)
New-NetFirewallRule -DisplayName "Pokemon Scanner backend" -Direction Inbound `
  -LocalPort 8000 -Protocol TCP -Action Allow -Profile Private

# run the backend exposed on the LAN
cd backend
.venv\Scripts\python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Then from the phone: `http://<this-PC's-IP>:8000/api/health` (find the IP with
`ipconfig`). The web UI can also be exposed with `npm run dev -- --host` in
`frontend/`. Only do this on a network you trust — there is no auth.

## Where the data lives

- SQLite database: `data/scanner.db` (`cards` = inventory, `cache` = scan cache)
- Uploaded images: `data/images/`, named by content hash

Delete `data/` to reset everything.

## How a scan works

1. The image's SHA-256 is checked against the cache — a repeat image makes
   **zero** API calls (only the price is re-fetched if older than 7 days;
   identity never goes stale).
2. On a miss, the identifier extracts name / collector number / set total —
   local OCR in `hybrid`/`ocr` mode (the photo is auto-detected, deskewed,
   and cropped to the card first), or the vision model in `claude`/`gemini`
   mode.
3. If a printed set code was read (modern cards), set code + number resolve
   to the exact print directly — done, deterministically. Otherwise TCGdex
   (keyless, free) is searched by name and candidates are narrowed by
   collector number and set size. If several prints remain, the vision
   provider picks the match from candidate reference images (in pure `ocr`
   mode this degrades to the first candidate, flagged `low`).
4. The result (with TCGPlayer/Cardmarket price when available) is written to
   the inventory and the cache.

Every scan gets a confidence badge (`high` / `medium` / `low`) — treat `low`
as "check this one by eye against the thumbnail".

Scanning another copy of a card you already own bumps that row's **Qty**
instead of adding a duplicate row (cards are deduplicated by their exact
catalog print id). The **✎** button on a row opens inline editing for any
field (name, set, number, rarity, quantity, confidence — backed by
`PATCH /api/cards/{id}`); the **×** deletes the card entirely (with
confirmation).

## Scanning a spread of cards at once

The **Scan a spread (many cards)** button in the web UI uploads one photo
containing any number of laid-out cards and shows a per-card result list in
reading order — matched-print thumbnails, prices, and amber "check against
the image" flags on low-confidence rows. Unidentifiable cards show as error
rows without failing the rest.

The same thing is available directly: `POST /api/scan_batch` finds each
card with OpenCV (local, free), crops and deskews it, and resolves all
crops concurrently:

```
curl -F "file=@spread.jpg" http://127.0.0.1:8000/api/scan_batch
```

Response: `{"detected": N, "cards": [...]}` in reading order — each entry is
either a scanned inventory row or an `{"error", "status"}` object for a crop
that couldn't be identified (one unreadable card never fails the batch).
Two crops of the same print in one photo become a single row with Qty 2.
`BATCH_CONCURRENCY` (default 4) bounds how many crops resolve in parallel.

The per-card resolution of the source photo is what limits OCR here: the
collector number needs roughly 15+ pixels of text height to read. Fewer
cards per photo → better numbers → more deterministic (free) resolutions.

## Exporting the inventory

The **Export CSV** / **Export Excel** buttons in the filter bar download the
table as a file. By default the export honors the currently applied filters
(export what you're looking at); tick **all cards (ignore filters)** to dump
the full inventory. The same thing is available directly:

```
GET /api/export?format=csv|xlsx[&set_name=..&rarity=..&price_min=..&price_max=..]
```

Prices are exported with their currency column — TCGPlayer prices are USD,
Cardmarket fallbacks are EUR.

## Handy scripts (run from `backend/`)

```powershell
# feed one local image to the vision step and print what it read
.venv\Scripts\python scripts\identify_one.py path\to\card.jpg

# exercise catalog lookup + print resolution against live TCGdex (no key needed)
.venv\Scripts\python scripts\catalog_test.py
```

## Environment variables

| Variable | Default | Purpose |
| --- | --- | --- |
| `IDENTIFIER_PROVIDER` | `hybrid` | `hybrid`, `ocr`, `claude`, or `gemini` |
| `OCR_FALLBACK_PROVIDER` | `claude` | Vision provider `hybrid` falls back to (`claude` or `gemini`) |
| `ANTHROPIC_API_KEY` | *(required for claude)* | Anthropic Console key, pay-as-you-go |
| `CLAUDE_MODEL` | `claude-haiku-4-5` | Claude model (`claude-sonnet-5` for the stronger one) |
| `GEMINI_API_KEY` | *(required for gemini)* | Google AI Studio key, free tier |
| `GEMINI_MODEL` | `gemini-2.5-flash` | Gemini model (keep to a free Flash tier) |
| `PRICE_STALE_DAYS` | `7` | Cached prices older than this are re-fetched |
| `BATCH_CONCURRENCY` | `4` | Cards resolved in parallel by `/api/scan_batch` |
| `SCANNER_DATA_DIR` | `<repo>/data` | Where the DB and images live |

The eval harness A/Bs providers and models directly (`ocr` needs no key):

```powershell
.venv\Scripts\python scripts\run_eval.py --provider ocr --sleep 0.5                 # free, deterministic
.venv\Scripts\python scripts\run_eval.py --provider claude                          # haiku
.venv\Scripts\python scripts\run_eval.py --provider claude --model claude-sonnet-5  # sonnet
.venv\Scripts\python scripts\run_eval.py --provider gemini
.venv\Scripts\python scripts\run_eval.py --provider hybrid                          # OCR + fallback
.venv\Scripts\python scripts\run_eval.py --provider ocr --degrade 0.4 --sleep 0.5   # at 40% resolution
```

`--degrade SCALE` downscales every image before identifying — a canary for
OCR resolution robustness. What matters is the resulting absolute size per
card: the collector line reads down to roughly 290×400 px, the name down to
~180×250. Below the number floor, OCR results degrade to `low`/error rather
than silently guessing wrong with `high` — verify that stays true when
touching the OCR heuristics (measured at `--degrade 0.4`: 1/4 correct, all
failures flagged `low` or 422, the 719×1000 source still resolving `high`).
