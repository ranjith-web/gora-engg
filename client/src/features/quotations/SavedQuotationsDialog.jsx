import { useEffect, useState } from "react";
import { toast } from "sonner";
import { savedStore } from "./savedStore";
import { formatINR } from "./quotationForm";

const when = (iso) =>
  new Date(iso).toLocaleString("en-IN", { day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });

/** Pop-up list of saved quotations: search, open, delete. */
export default function SavedQuotationsDialog({ open, currentId, onClose, onOpen, onDeleted }) {
  const [rows, setRows] = useState(null); // null = loading
  const [error, setError] = useState("");
  const [search, setSearch] = useState("");
  const [busyId, setBusyId] = useState(null);

  useEffect(() => {
    if (!open) return undefined;
    let live = true;
    setRows(null);
    setError("");
    setSearch("");
    savedStore.list()
      .then((r) => live && setRows(r))
      .catch((e) => live && setError(e.message));
    const onKey = (e) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => { live = false; window.removeEventListener("keydown", onKey); };
  }, [open, onClose]);

  if (!open) return null;

  const term = search.trim().toLowerCase();
  const shown = (rows || []).filter((r) => !term || `${r.subject} ${r.customer}`.toLowerCase().includes(term));

  const remove = async (r) => {
    if (!window.confirm(`Delete the saved quotation “${r.subject || "Untitled"}”? This cannot be undone.`)) return;
    setBusyId(r.id);
    try {
      await savedStore.remove(r.id);
      setRows((list) => list.filter((x) => x.id !== r.id));
      onDeleted(r.id);
      toast.success("Deleted.");
    } catch (e) {
      toast.error(e.message, { duration: 8000 });
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-black/40 p-4 sm:p-10" onMouseDown={onClose}>
      <div role="dialog" aria-modal="true" aria-labelledby="saved-title"
        className="w-full max-w-3xl rounded-lg bg-white shadow-xl" onMouseDown={(e) => e.stopPropagation()}>
        <div className="flex items-center justify-between gap-3 border-b hairline p-5">
          <div>
            <h2 id="saved-title" className="font-display text-lg font-bold text-ink">Saved quotations</h2>
            <p className="text-xs text-stone-500">Kept in this browser on this computer. Clearing the browser’s data deletes them.</p>
          </div>
          <button type="button" onClick={onClose} aria-label="Close"
            className="rounded-md px-2 py-1 text-stone-500 hover:bg-stone-100 hover:text-ink">✕</button>
        </div>

        <div className="p-5">
          <input type="search" autoFocus placeholder="Search by subject or customer…" value={search}
            onChange={(e) => setSearch(e.target.value)}
            className="w-full rounded-md border hairline bg-white px-3 py-2 text-sm focus:border-accent-brand focus:outline-none focus:ring-2 focus:ring-accent-brand/15" />

          <div className="mt-4">
            {error && <p role="alert" className="rounded-md bg-red-50 p-3 text-sm text-red-700">{error}</p>}
            {!error && rows === null && <p className="py-8 text-center text-sm text-stone-500">Loading…</p>}
            {!error && rows?.length === 0 && (
              <p className="py-8 text-center text-sm text-stone-500">No saved quotations yet. Use “Save” on a quotation to keep it here.</p>
            )}
            {!error && rows?.length > 0 && shown.length === 0 && (
              <p className="py-8 text-center text-sm text-stone-500">Nothing matches “{search}”.</p>
            )}
            {shown.length > 0 && (
              <ul className="divide-y hairline rounded-md border hairline">
                {shown.map((r) => (
                  <li key={r.id} className={`flex flex-wrap items-center gap-3 p-3 sm:flex-nowrap ${r.id === currentId ? "bg-accent-soft" : ""}`}>
                    <div className="min-w-0 flex-1">
                      <p className="truncate text-sm font-semibold text-ink">{r.subject || "Untitled"}</p>
                      <p className="truncate text-xs text-stone-500">
                        {r.customer || "No customer"} · saved {when(r.updatedAt)}
                        {r.id === currentId && " · open now"}
                      </p>
                    </div>
                    <span className="text-sm tabular-nums text-stone-700">₹ {formatINR(Number(r.total))}</span>
                    <div className="flex gap-2">
                      <button type="button" onClick={() => onOpen(r.id)}
                        className="rounded-md bg-accent-brand px-3 py-1.5 text-xs font-semibold text-white hover:bg-accent-hover">Open</button>
                      <button type="button" onClick={() => remove(r)} disabled={busyId === r.id}
                        className="rounded-md border hairline px-3 py-1.5 text-xs font-semibold text-stone-600 hover:border-red-300 hover:text-red-600 disabled:opacity-50">
                        {busyId === r.id ? "Deleting…" : "Delete"}
                      </button>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
