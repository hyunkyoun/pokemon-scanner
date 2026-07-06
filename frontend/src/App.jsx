import { useEffect, useMemo, useRef, useState } from "react";

const EMPTY_FILTERS = { set: "", rarity: "", priceMin: "", priceMax: "" };

function formatPrice(price, currency) {
  if (price == null) return "—";
  return `${price.toFixed(2)} ${currency || ""}`.trim();
}

function formatDate(iso) {
  if (!iso) return "—";
  return new Date(iso).toLocaleString();
}

function unique(values) {
  return [...new Set(values.filter(Boolean))].sort();
}

function matchesFilters(card, f) {
  if (f.set && card.set_name !== f.set) return false;
  if (f.rarity && card.rarity !== f.rarity) return false;
  if (f.priceMin !== "" && (card.price == null || card.price < Number(f.priceMin))) return false;
  if (f.priceMax !== "" && (card.price == null || card.price > Number(f.priceMax))) return false;
  return true;
}

function ConfidenceBadge({ value }) {
  if (!value) return null;
  return <span className={`badge badge-${value}`}>{value}</span>;
}

function LastScanPanel({ scan }) {
  if (!scan) return null;
  return (
    <div className={`last-scan ${scan.confidence === "low" ? "last-scan-warn" : ""}`}>
      {scan.image_url && <img src={scan.image_url} alt="matched print" />}
      <div>
        <strong>{scan.name}</strong> — {scan.set_name} #{scan.card_number}
        <div className="muted">
          {scan.rarity} · {formatPrice(scan.price, scan.price_currency)}
          {scan.quantity > 1 && ` · ${scan.quantity} in collection`}
          {scan.cached && " · from cache"}
        </div>
        <div>
          match confidence: <ConfidenceBadge value={scan.confidence} />
          {scan.confidence === "low" && (
            <span className="muted"> — double-check this one against the image</span>
          )}
        </div>
      </div>
    </div>
  );
}

export default function App() {
  const [cards, setCards] = useState([]);
  const [filters, setFilters] = useState(EMPTY_FILTERS);
  const [lastScan, setLastScan] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const [exportAll, setExportAll] = useState(false);
  const fileInput = useRef(null);

  useEffect(() => {
    fetch("/api/cards")
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(`Backend error ${r.status}`))))
      .then(setCards)
      .catch((e) => setError(`Could not load inventory: ${e.message}. Is the backend running?`));
  }, []);

  async function onUpload(event) {
    const file = event.target.files?.[0];
    if (!file) return;
    setBusy(true);
    setError(null);
    const form = new FormData();
    form.append("file", file);
    try {
      const res = await fetch("/api/scan", { method: "POST", body: form });
      const body = await res.json();
      if (!res.ok) throw new Error(body.detail || `Scan failed (HTTP ${res.status})`);
      setCards((prev) => [body, ...prev]);
      setLastScan(body);
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
      if (fileInput.current) fileInput.current.value = "";
    }
  }

  async function removeCopy(card) {
    try {
      const res = await fetch(`/api/cards/${card.id}/remove_copy`, { method: "POST" });
      const body = await res.json();
      if (!res.ok) throw new Error(body.detail || `Remove failed (HTTP ${res.status})`);
      if (body.deleted) {
        setCards((prev) => prev.filter((c) => c.id !== card.id));
      } else {
        setCards((prev) => prev.map((c) => (c.id === card.id ? body : c)));
      }
    } catch (e) {
      setError(e.message);
    }
  }

  async function deleteCard(card) {
    const label = card.quantity > 1 ? `${card.name} (all ${card.quantity} copies)` : card.name;
    if (!window.confirm(`Delete ${label} from the inventory?`)) return;
    try {
      const res = await fetch(`/api/cards/${card.id}`, { method: "DELETE" });
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        throw new Error(body.detail || `Delete failed (HTTP ${res.status})`);
      }
      setCards((prev) => prev.filter((c) => c.id !== card.id));
    } catch (e) {
      setError(e.message);
    }
  }

  function exportFile(format) {
    const params = new URLSearchParams({ format });
    if (!exportAll) {
      if (filters.set) params.set("set_name", filters.set);
      if (filters.rarity) params.set("rarity", filters.rarity);
      if (filters.priceMin !== "") params.set("price_min", filters.priceMin);
      if (filters.priceMax !== "") params.set("price_max", filters.priceMax);
    }
    window.location.href = `/api/export?${params}`;
  }

  const sets = useMemo(() => unique(cards.map((c) => c.set_name)), [cards]);
  const rarities = useMemo(() => unique(cards.map((c) => c.rarity)), [cards]);
  const visible = cards.filter((c) => matchesFilters(c, filters));
  const setFilter = (key) => (e) => setFilters({ ...filters, [key]: e.target.value });

  return (
    <main>
      <h1>Pokemon Card Scanner</h1>

      <section className="scan-box">
        <label className={`upload-btn ${busy ? "disabled" : ""}`}>
          {busy ? "Scanning…" : "Scan a card (upload image)"}
          <input ref={fileInput} type="file" accept="image/*" onChange={onUpload} disabled={busy} hidden />
        </label>
        {error && <div className="error">{error}</div>}
        <LastScanPanel scan={lastScan} />
      </section>

      <section className="filters">
        <select value={filters.set} onChange={setFilter("set")}>
          <option value="">All sets</option>
          {sets.map((s) => (
            <option key={s}>{s}</option>
          ))}
        </select>
        <select value={filters.rarity} onChange={setFilter("rarity")}>
          <option value="">All rarities</option>
          {rarities.map((r) => (
            <option key={r}>{r}</option>
          ))}
        </select>
        <input
          type="number" min="0" step="0.01" placeholder="Min price"
          value={filters.priceMin} onChange={setFilter("priceMin")}
        />
        <input
          type="number" min="0" step="0.01" placeholder="Max price"
          value={filters.priceMax} onChange={setFilter("priceMax")}
        />
        <button onClick={() => setFilters(EMPTY_FILTERS)}>Clear</button>
        <span className="muted">
          {visible.length} of {cards.length} cards (
          {visible.reduce((sum, c) => sum + (c.quantity || 1), 0)} copies)
        </span>
        <span className="export-group">
          <button onClick={() => exportFile("csv")}>Export CSV</button>
          <button onClick={() => exportFile("xlsx")}>Export Excel</button>
          <label className="muted export-all">
            <input
              type="checkbox"
              checked={exportAll}
              onChange={(e) => setExportAll(e.target.checked)}
            />
            all cards (ignore filters)
          </label>
        </span>
      </section>

      <table>
        <thead>
          <tr>
            <th>Name</th>
            <th>Set</th>
            <th>#</th>
            <th>Rarity</th>
            <th>Qty</th>
            <th>Price</th>
            <th>Confidence</th>
            <th>Scanned</th>
            <th></th>
          </tr>
        </thead>
        <tbody>
          {visible.map((c) => (
            <tr key={c.id}>
              <td>{c.name}</td>
              <td>{c.set_name}</td>
              <td>{c.card_number}</td>
              <td>{c.rarity}</td>
              <td>
                {c.quantity || 1}
                {(c.quantity || 1) > 1 && (
                  <button
                    className="minus-btn"
                    title="Remove one copy"
                    onClick={() => removeCopy(c)}
                  >
                    −
                  </button>
                )}
              </td>
              <td>{formatPrice(c.price, c.price_currency)}</td>
              <td>
                <ConfidenceBadge value={c.confidence} />
              </td>
              <td className="muted">{formatDate(c.scanned_at)}</td>
              <td>
                <button
                  className="delete-btn"
                  title="Delete this card"
                  onClick={() => deleteCard(c)}
                >
                  ×
                </button>
              </td>
            </tr>
          ))}
          {visible.length === 0 && (
            <tr>
              <td colSpan="9" className="muted center">
                {cards.length === 0 ? "No cards scanned yet." : "No cards match the filters."}
              </td>
            </tr>
          )}
        </tbody>
      </table>
    </main>
  );
}
