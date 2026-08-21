# Stage 4 — Ray-Ban Meta Glasses Companion App (Mac Setup Guide)

Self-contained guide for building the iOS companion app on the MacBook. The
scanner backend/frontend stay on the Windows PC; the Mac builds the SwiftUI
app that captures a card photo through the glasses and sends it to the
existing backend. Nothing in this document changes the Windows-side code.

## Architecture at a glance

```
Ray-Ban Meta Gen 1 ──Bluetooth──▶ iPhone (CardScanner app, DAT SDK)
                                     │  POST /api/scan (one card)
                                     │  POST /api/scan_batch (a spread of cards)
                                     ▼
                     Windows PC ── FastAPI backend (identify + price + inventory)
```

The backend detects/crops each card in a photo itself (OpenCV) and, in the
default `hybrid` mode, identifies modern cards deterministically with local
OCR — the phone app just needs to send a sharp photo. Use `/api/scan` when
the frame contains one card, `/api/scan_batch` for a table spread; the batch
response lists each detected card (or a per-card error) in reading order.

## Confirmed facts (from Meta's official docs, 2026-07-05)

- **Ray-Ban Meta Gen 1 is supported** by the Wearables Device Access Toolkit
  (DAT). Source: developers.meta.com/wearables/faq/
- The camera API supports **both** continuous streaming (720×1280 / 504×896 /
  360×640 at 2–30 fps over Bluetooth, automatic quality ladder) **and**
  on-demand **`capturePhoto`** (requires an active StreamSession; returns a
  `PhotoData` object — raw bytes + EXIF).
  Source: wearables.developer.meta.com/docs/build-integration-ios/
- Design implication: use the **stream only for framing**, and **photo
  capture for the actual scan** — stream frames are too low-res to reliably
  read collector numbers like "4/102".
- DAT is in **Developer Preview**: publishing to the App Store is not
  available, but personal sideloading through Xcode is exactly the use case.
- iOS SDK: https://github.com/facebook/meta-wearables-dat-ios
  (Swift Package Manager; modules `MWDATCore`, `MWDATCamera`,
  `MWDATMockDevice`). The repo ships `AGENTS.md` guidance for AI-assisted
  development.
- Meta runs a **live-docs MCP server** for coding agents:
  `https://mcp.developer.meta.com/wearables` (tool: `search_dat_docs`).

## 1. Xcode setup (on this Mac)

1. Install **Xcode** from the Mac App Store (~15 GB — start the download
   first). Launch once, accept the license, let it install iOS components.
2. **Sign in**: Xcode → Settings → Accounts → add your Apple ID. The free
   "Personal Team" is enough to install on your own iPhone. Caveat: apps
   signed with a free team expire after **7 days** — re-run from Xcode to
   refresh ($99/yr Apple Developer Program removes the limit).
3. **Create the project**: File → New → Project → iOS → App.
   - Product name: `CardScanner`
   - Interface: **SwiftUI**, Language: **Swift**
   - Team: your Personal Team; bundle id like `com.yourname.cardscanner`
4. **Add the DAT package**: File → Add Package Dependencies →
   `https://github.com/facebook/meta-wearables-dat-ios` → add the
   `MWDATCore`, `MWDATCamera`, and `MWDATMockDevice` products.

## 2. iPhone + Meta prep

1. Connect the iPhone by cable once and trust the computer. Enable
   **Developer Mode** (Settings → Privacy & Security → Developer Mode — the
   toggle appears after Xcode's first install attempt).
2. Glasses paired in the **Meta AI app**; firmware up to date.
3. Enable **Developer Mode in the Meta AI app**: tap the app version number
   five times, then toggle it on.
4. Check the Wearables Developer Center setup page
   (https://wearables.developer.meta.com/docs) for the app-registration step
   that links your app to the toolkit.

## 3. Claude Code on the Mac

```sh
npm install -g @anthropic-ai/claude-code
cd path/to/CardScanner        # the Xcode project folder
claude mcp add --transport http meta-dat https://mcp.developer.meta.com/wearables
claude
```

Workflow: Claude Code writes the Swift code in the terminal; Xcode stays open
for build/run/signing (Cmd+R deploys to the Simulator or the phone).

## 4. Windows-side prep (run on the PC, already in its README)

The backend must be reachable from the iPhone over Wi-Fi:

```powershell
# once, in an admin PowerShell:
New-NetFirewallRule -DisplayName "Pokemon Scanner backend" -Direction Inbound `
  -LocalPort 8000 -Protocol TCP -Action Allow -Profile Private

# run the backend LAN-exposed:
cd backend
.venv\Scripts\python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Sanity check from iPhone Safari: `http://192.168.1.154:8000/api/health`
(IP as of 2026-07-05 — re-check with `ipconfig` on the PC if it stops
responding; make the URL editable in the app).

## 5. Backend API contract (already built — the app only calls it)

- Base URL: `http://192.168.1.154:8000` (user-editable, persisted)
- `GET /api/health` → `{"status": "ok", ...}`
- `POST /api/scan` — multipart/form-data, one field named `file` with JPEG
  bytes. 200 response:
  `{id, catalog_id, name, set_name, set_code, card_number, rarity, price,
  price_currency, confidence: "high"|"medium"|"low", quantity, cached, image_url}`
- Errors: 422 (unreadable card), 429 (rate limited), 502 (vision provider
  error) — body `{"detail": "human-readable message"}`.

## 6. Paste this prompt into Claude Code

```
I'm building a SwiftUI iOS companion app for my Ray-Ban Meta (Gen 1) glasses using the
Meta Wearables Device Access Toolkit (DAT). The Xcode project ("CardScanner", SwiftUI)
already exists and the DAT Swift package is added (github.com/facebook/meta-wearables-dat-ios;
modules MWDATCore, MWDATCamera, MWDATMockDevice).

The app is a remote capture trigger for an existing Pokémon card scanner. A FastAPI backend
on my home network does all identification — do NOT rebuild any of that.

Backend contract:
- Base URL: http://192.168.1.154:8000 — make this user-editable in a small settings screen
  and persist it (my DHCP address can change).
- GET /api/health → {"status":"ok", ...}
- POST /api/scan — multipart/form-data with one field named "file" containing JPEG bytes.
  200 response JSON: {id, catalog_id, name, set_name, set_code, card_number, rarity,
  price, price_currency, confidence: "high"|"medium"|"low", quantity, cached: bool, image_url}
- Error statuses 422 (unreadable card), 429 (rate limited), 502 (vision provider error),
  body {"detail": "human-readable message"} — surface detail to the user.

Build in this order, one verifiable step at a time — prove each works before the next:
1. Glasses connection: DAT registration + device discovery with a status indicator.
   Wire everything against the Mock Device Kit (MWDATMockDevice) first so steps 1–3
   are verifiable in the Simulator before touching hardware.
2. Viewfinder: a low-resolution StreamSession preview so I can frame the card.
3. Capture: a large capture button that calls capturePhoto on the active stream session,
   receives PhotoData, and POSTs its bytes to /api/scan with a spinner while waiting.
4. Result view: name, set, card number, rarity, price + currency, confidence badge
   (green/amber/red), "×N in collection" from quantity, and a "from cache" tag when
   cached is true. Keep a scrollable history of this session's scans.
5. Speak each result aloud ("Charizard, Celebrations, 262 euros, medium confidence").
   Prefer routing audio through the glasses' open-ear speakers if DAT exposes audio
   output on Gen 1; otherwise use AVSpeechSynthesizer on the phone. The glasses have
   no display, so audio is the primary feedback channel.

Constraints:
- Use the connected Meta DAT MCP (search_dat_docs) for exact SDK usage — never guess
  DAT method names. The SDK repo also ships AGENTS.md guidance; follow it.
- Dependencies: DAT SDK only. Plain URLSession for networking. iOS 17+ target.
- Handle camera/Bluetooth permission prompts properly.
- Small, readable SwiftUI; one concern per file.

After each step, tell me exactly what to run or tap to verify it.
```

## 7. Zero-code fallbacks (work before the app exists)

- **Tier 0**: "Hey Meta, take a photo" → photo syncs to the iPhone camera
  roll via the Meta AI app → upload it through the scanner web UI
  (`http://<pc-ip>:5173`, after `npm run dev -- --host` on the PC).
- **Tier 1**: an iOS Shortcut that POSTs the latest photo (or a share-sheet
  selection) as multipart form data (field `file`) to
  `http://<pc-ip>:8000/api/scan`.

Both let you start collecting glasses-captured card photos immediately —
those become the Stage 3 full-set eval images.

## 8. After the app works

Capture 30–50 cards through the glasses → on the PC, copy the stored images
from `data/images/` into `eval/images/`, label them in `eval/labels.csv`, and
run `backend/scripts/run_eval.py`. That produces the accuracy number for the
complete glasses-to-inventory product.
