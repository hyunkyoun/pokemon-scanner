# Pokemon Card Scanner

Personal tool: upload a photo of a Pokemon card, identify the exact print with
a vision model (Claude or Gemini) + the TCGdex catalog, attach a market price,
and keep everything in a local SQLite inventory with a filterable web UI.

## Setup

### 1. Vision provider API key (required for scanning)

The scanner supports two vision providers behind the same interface, selected
with `IDENTIFIER_PROVIDER` in `.env`:

- **`claude`** (default) — Anthropic API, pay-as-you-go (no free tier; fund a
  key at [console.anthropic.com](https://console.anthropic.com)). Default
  model is `claude-haiku-4-5` (≈$0.003–0.015 per new scan); set
  `CLAUDE_MODEL=claude-sonnet-5` for the stronger, ~3× pricier model.
- **`gemini`** — Google AI Studio free tier
  ([key here](https://aistudio.google.com/apikey)), `gemini-2.5-flash` by
  default. Free but rate-limited; 429/503 errors surface in the UI — retry.

Put the key(s) in a `.env` file in the project root:

```
IDENTIFIER_PROVIDER=claude
ANTHROPIC_API_KEY=sk-ant-...
GEMINI_API_KEY=...            # only needed if you switch back to gemini
```

(Real environment variables also work and take precedence over `.env`.) The
`.env` file is gitignored — keys are never committed. Repeat scans of the
same image hit the local cache and cost nothing on either provider.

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
2. On a miss, Gemini extracts name / collector number / set total from the
   photo.
3. TCGdex (keyless, free) is searched by name; candidates are narrowed by
   collector number and set size. If several prints remain, Gemini picks the
   match from candidate reference images.
4. The result (with TCGPlayer/Cardmarket price when available) is written to
   the inventory and the cache.

Every scan gets a confidence badge (`high` / `medium` / `low`) — treat `low`
as "check this one by eye against the thumbnail".

Scanning another copy of a card you already own bumps that row's **Qty**
instead of adding a duplicate row (cards are deduplicated by their exact
catalog print id). The **−** button next to a Qty above 1 removes one copy;
the **×** at the end of the row deletes the card entirely (with confirmation).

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
| `IDENTIFIER_PROVIDER` | `claude` | Vision provider: `claude` or `gemini` |
| `ANTHROPIC_API_KEY` | *(required for claude)* | Anthropic Console key, pay-as-you-go |
| `CLAUDE_MODEL` | `claude-haiku-4-5` | Claude model (`claude-sonnet-5` for the stronger one) |
| `GEMINI_API_KEY` | *(required for gemini)* | Google AI Studio key, free tier |
| `GEMINI_MODEL` | `gemini-2.5-flash` | Gemini model (keep to a free Flash tier) |
| `PRICE_STALE_DAYS` | `7` | Cached prices older than this are re-fetched |
| `SCANNER_DATA_DIR` | `<repo>/data` | Where the DB and images live |

The eval harness A/Bs providers and models directly:

```powershell
.venv\Scripts\python scripts\run_eval.py --provider claude                          # haiku
.venv\Scripts\python scripts\run_eval.py --provider claude --model claude-sonnet-5  # sonnet
.venv\Scripts\python scripts\run_eval.py --provider gemini
```
