import { useEffect, useMemo, useRef, useState } from "react";

const EMPTY_FILTERS = { set: "", rarity: "" };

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
  return true;
}

function Pokeball({ size = 24, className = "" }) {
  return (
    <svg
      className={`pokeball ${className}`}
      width={size}
      height={size}
      viewBox="0 0 100 100"
      aria-hidden="true"
    >
      <circle cx="50" cy="50" r="46" fill="#fff" stroke="#22223a" strokeWidth="7" />
      <path d="M4 50 a46 46 0 0 1 92 0 Z" fill="#ee3d3d" />
      <rect x="4" y="45" width="92" height="10" fill="#22223a" />
      <circle cx="50" cy="50" r="16" fill="#22223a" />
      <circle cx="50" cy="50" r="11" fill="#fff" stroke="#22223a" strokeWidth="4" />
    </svg>
  );
}

function ConfidenceBadge({ value }) {
  if (!value) return null;
  return <span className={`badge badge-${value}`}>{value}</span>;
}

function Dropdown({ value, placeholder, options, onChange }) {
  const [open, setOpen] = useState(false);
  const ref = useRef(null);

  useEffect(() => {
    if (!open) return;
    const onDown = (e) => {
      if (ref.current && !ref.current.contains(e.target)) setOpen(false);
    };
    const onKey = (e) => {
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const pick = (v) => {
    onChange(v);
    setOpen(false);
  };

  return (
    <div className="dropdown" ref={ref}>
      <button
        type="button"
        className="dropdown-toggle"
        aria-haspopup="listbox"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        <span className={value ? "" : "dropdown-placeholder"}>{value || placeholder}</span>
        <Pokeball size={16} className={`dropdown-ball ${open ? "flipped" : ""}`} />
      </button>
      {open && (
        <ul className="dropdown-menu" role="listbox">
          <li
            role="option"
            aria-selected={!value}
            className={value ? "" : "selected"}
            onClick={() => pick("")}
          >
            {placeholder}
          </li>
          {options.map((o) => (
            <li
              key={o}
              role="option"
              aria-selected={o === value}
              className={o === value ? "selected" : ""}
              onClick={() => pick(o)}
            >
              {o}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function LastScanPanel({ scan }) {
  if (!scan) return null;
  return (
    <div className={`last-scan pop-in ${scan.confidence === "low" ? "last-scan-warn" : ""}`}>
      {scan.image_url && <img src={scan.image_url} alt="matched print" />}
      <div>
        <strong>{scan.name}</strong> — {scan.set_name} #{scan.card_number}
        <div className="muted">
          {scan.rarity} · {formatPrice(scan.price, scan.price_currency)}
          {scan.quantity > 1 && ` · ${scan.quantity} in collection`}
          {scan.cached && " · from cache"}
        </div>
        <div>
          confidence: <ConfidenceBadge value={scan.confidence} />
          {scan.confidence === "low" && (
            <span className="muted"> — double-check against the image</span>
          )}
        </div>
      </div>
    </div>
  );
}

function BatchResultPanel({ batch }) {
  if (!batch) return null;
  const failed = batch.cards.filter((c) => c.error).length;
  return (
    <div className="batch-result">
      <div className="muted">
        {batch.detected} card{batch.detected === 1 ? "" : "s"} detected
        {failed > 0 && ` · ${failed} could not be identified`}
      </div>
      {batch.cards.map((c, i) =>
        c.error ? (
          <div
            key={i}
            className="batch-row batch-row-error pop-in"
            style={{ animationDelay: `${i * 70}ms` }}
          >
            <span className="batch-pos">{i + 1}</span>
            <span>{c.error}</span>
          </div>
        ) : (
          <div
            key={i}
            className={`batch-row pop-in ${c.confidence === "low" ? "batch-row-warn" : ""}`}
            style={{ animationDelay: `${i * 70}ms` }}
          >
            <span className="batch-pos">{i + 1}</span>
            {c.image_url && <img src={c.image_url} alt="matched print" />}
            <span className="batch-main">
              <strong>{c.name}</strong> — {c.set_name} #{c.card_number}
              <span className="muted">
                {" "}
                · {formatPrice(c.price, c.price_currency)}
                {c.quantity > 1 && ` · ${c.quantity} in collection`}
              </span>
            </span>
            <ConfidenceBadge value={c.confidence} />
          </div>
        )
      )}
    </div>
  );
}

export default function App() {
  const [cards, setCards] = useState([]);
  const [filters, setFilters] = useState(EMPTY_FILTERS);
  const [lastScan, setLastScan] = useState(null);
  const [lastBatch, setLastBatch] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const [exportAll, setExportAll] = useState(false);
  const [editingId, setEditingId] = useState(null);
  const [draft, setDraft] = useState({});
  const fileInput = useRef(null);
  const batchInput = useRef(null);

  useEffect(() => {
    fetch("/api/cards")
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(`Backend error ${r.status}`))))
      .then(setCards)
      .catch((e) => setError(`Could not load inventory: ${e.message}. Is the backend running?`));
  }, []);

  // The same row can come back twice (a rescan bumps quantity instead of
  // inserting): replace by id when known, else prepend.
  function mergeRow(prev, row) {
    return prev.some((c) => c.id === row.id)
      ? prev.map((c) => (c.id === row.id ? { ...c, ...row } : c))
      : [row, ...prev];
  }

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
      setCards((prev) => mergeRow(prev, body));
      setLastScan(body);
      setLastBatch(null);
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
      if (fileInput.current) fileInput.current.value = "";
    }
  }

  async function onUploadBatch(event) {
    const file = event.target.files?.[0];
    if (!file) return;
    setBusy(true);
    setError(null);
    const form = new FormData();
    form.append("file", file);
    try {
      const res = await fetch("/api/scan_batch", { method: "POST", body: form });
      const body = await res.json();
      if (!res.ok) throw new Error(body.detail || `Batch scan failed (HTTP ${res.status})`);
      setCards((prev) => body.cards.filter((c) => !c.error).reduce(mergeRow, prev));
      setLastBatch(body);
      setLastScan(null);
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
      if (batchInput.current) batchInput.current.value = "";
    }
  }

  function startEdit(card) {
    setEditingId(card.id);
    setDraft({
      name: card.name || "",
      set_name: card.set_name || "",
      card_number: card.card_number || "",
      rarity: card.rarity || "",
      quantity: card.quantity || 1,
      confidence: card.confidence || "",
    });
  }

  async function saveEdit(card) {
    const payload = {
      ...draft,
      quantity: Math.max(1, parseInt(draft.quantity, 10) || 1),
      confidence: draft.confidence || null,
    };
    try {
      const res = await fetch(`/api/cards/${card.id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const body = await res.json();
      if (!res.ok) throw new Error(body.detail || `Update failed (HTTP ${res.status})`);
      setCards((prev) => prev.map((c) => (c.id === card.id ? body : c)));
      setEditingId(null);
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
    }
    window.location.href = `/api/export?${params}`;
  }

  const sets = useMemo(() => unique(cards.map((c) => c.set_name)), [cards]);
  const rarities = useMemo(() => unique(cards.map((c) => c.rarity)), [cards]);
  const visible = cards.filter((c) => matchesFilters(c, filters));
  const noResults = !lastScan && !lastBatch && !error;

  return (
    <main>
      <div className="sky" aria-hidden="true">
        <div className="cloud cloud-1" />
        <div className="cloud cloud-2" />
        <div className="cloud cloud-3" />
      </div>

      <div className="layout">
        <header className="masthead pop-in">
          <Pokeball size={52} className="logo-ball" />
          <div>
            <h1>Pokemon Card Scanner</h1>
            <div className="tagline">Gotta scan &rsquo;em all!</div>
          </div>
        </header>

        <div className="panel table-panel pop-in">
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  <th>Name</th>
                  <th>Set</th>
                  <th>#</th>
                  <th>Rarity</th>
                  <th>Qty</th>
                  <th>Confidence</th>
                  <th>Scanned</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {visible.map((c, i) =>
                  editingId === c.id ? (
                    <tr key={c.id} className="row-editing">
                      <td>
                        <input
                          className="edit-input"
                          value={draft.name}
                          onChange={(e) => setDraft({ ...draft, name: e.target.value })}
                        />
                      </td>
                      <td>
                        <input
                          className="edit-input"
                          value={draft.set_name}
                          onChange={(e) => setDraft({ ...draft, set_name: e.target.value })}
                        />
                      </td>
                      <td>
                        <input
                          className="edit-input edit-input-sm"
                          value={draft.card_number}
                          onChange={(e) => setDraft({ ...draft, card_number: e.target.value })}
                        />
                      </td>
                      <td>
                        <input
                          className="edit-input"
                          value={draft.rarity}
                          onChange={(e) => setDraft({ ...draft, rarity: e.target.value })}
                        />
                      </td>
                      <td>
                        <input
                          className="edit-input edit-input-sm"
                          type="number"
                          min="1"
                          value={draft.quantity}
                          onChange={(e) => setDraft({ ...draft, quantity: e.target.value })}
                        />
                      </td>
                      <td>
                        <select
                          className="edit-input"
                          value={draft.confidence}
                          onChange={(e) => setDraft({ ...draft, confidence: e.target.value })}
                        >
                          <option value="">—</option>
                          <option value="high">high</option>
                          <option value="medium">medium</option>
                          <option value="low">low</option>
                        </select>
                      </td>
                      <td className="muted">{formatDate(c.scanned_at)}</td>
                      <td className="cell-actions">
                        <button className="icon-btn save-btn" title="Save" onClick={() => saveEdit(c)}>
                          ✓
                        </button>
                        <button
                          className="icon-btn cancel-btn"
                          title="Cancel"
                          onClick={() => setEditingId(null)}
                        >
                          ×
                        </button>
                      </td>
                    </tr>
                  ) : (
                    <tr key={c.id} className="row-in" style={{ animationDelay: `${Math.min(i, 12) * 45}ms` }}>
                      <td className="cell-name">{c.name}</td>
                      <td>{c.set_name}</td>
                      <td>{c.card_number}</td>
                      <td>{c.rarity}</td>
                      <td>{c.quantity || 1}</td>
                      <td>
                        <ConfidenceBadge value={c.confidence} />
                      </td>
                      <td className="muted">{formatDate(c.scanned_at)}</td>
                      <td className="cell-actions">
                        <button className="icon-btn edit-btn" title="Edit this card" onClick={() => startEdit(c)}>
                          ✎
                        </button>
                        <button
                          className="icon-btn delete-btn"
                          title="Delete this card"
                          onClick={() => deleteCard(c)}
                        >
                          ×
                        </button>
                      </td>
                    </tr>
                  )
                )}
                {visible.length === 0 && (
                  <tr>
                    <td colSpan="8" className="center">
                      <div className="empty-state">
                        <Pokeball size={64} className="empty-ball" />
                        <div>
                          {cards.length === 0
                            ? "No cards caught yet — scan one!"
                            : "No cards match the filters."}
                        </div>
                      </div>
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>

        <aside className="side">
          <section className="filters panel pop-in">
            <h2>Filters</h2>
            <Dropdown
              value={filters.set}
              placeholder="All sets"
              options={sets}
              onChange={(v) => setFilters({ ...filters, set: v })}
            />
            <Dropdown
              value={filters.rarity}
              placeholder="All rarities"
              options={rarities}
              onChange={(v) => setFilters({ ...filters, rarity: v })}
            />
            <div className="filter-row">
              <button onClick={() => setFilters(EMPTY_FILTERS)}>Clear</button>
              <span className="muted">
                {visible.length} of {cards.length} cards (
                {visible.reduce((sum, c) => sum + (c.quantity || 1), 0)} copies)
              </span>
            </div>
            <div className="filter-row">
              <button onClick={() => exportFile("csv")}>Export CSV</button>
              <button onClick={() => exportFile("xlsx")}>Export Excel</button>
            </div>
            <label className="muted export-all">
              <input
                type="checkbox"
                checked={exportAll}
                onChange={(e) => setExportAll(e.target.checked)}
              />
              all cards (ignore filters)
            </label>
          </section>

          <section className="scan-box panel pop-in">
            <h2>Scan</h2>
            <div className="scan-buttons">
              <label className={`upload-btn ${busy ? "disabled" : ""}`}>
                {busy ? <Pokeball size={20} className="spinner" /> : <Pokeball size={20} />}
                {busy ? "Scanning…" : "Scan a card"}
                <input ref={fileInput} type="file" accept="image/*" onChange={onUpload} disabled={busy} hidden />
              </label>
              <label className={`upload-btn upload-btn-secondary ${busy ? "disabled" : ""}`}>
                {busy ? <Pokeball size={20} className="spinner" /> : <Pokeball size={20} />}
                {busy ? "Scanning…" : "Scan a spread"}
                <input ref={batchInput} type="file" accept="image/*" onChange={onUploadBatch} disabled={busy} hidden />
              </label>
            </div>
            {error && <div className="error shake">{error}</div>}
            {noResults && (
              <div className="scan-hint">
                <Pokeball size={44} className="empty-ball" />
                <div>Scan results will pop up here.</div>
              </div>
            )}
            <div className="scan-results">
              <LastScanPanel scan={lastScan} />
              <BatchResultPanel batch={lastBatch} />
            </div>
          </section>
        </aside>
      </div>
    </main>
  );
}
