// Saved quotations, kept in this browser's localStorage.
// They stay on this computer and browser only, and are lost if the browser's
// site data is cleared. Each entry: { id, subject, customer, total, createdAt, updatedAt, data }.

const KEY = "gora.savedQuotations.v1";

const newId = () =>
  globalThis.crypto?.randomUUID?.() || `q${Date.now().toString(36)}${Math.random().toString(36).slice(2, 8)}`;

function readAll() {
  try {
    const list = JSON.parse(localStorage.getItem(KEY) || "[]");
    return Array.isArray(list) ? list : [];
  } catch {
    throw new Error("Saved quotations can't be read in this browser (storage is blocked or private browsing is on).");
  }
}

function writeAll(list) {
  try {
    localStorage.setItem(KEY, JSON.stringify(list));
  } catch {
    throw new Error("Could not save: the browser's storage is full or blocked. Delete some saved quotations and try again.");
  }
}

const totalOf = (data) =>
  (data.sections || []).reduce(
    (sum, s) => sum + (s.items || []).reduce((t, i) => t + (Number.isFinite(Number(i.amount)) ? Number(i.amount) : 0), 0),
    0,
  );

const summary = ({ data, ...row }) => row;

// Async like a server call, so the page doesn't care where quotations are stored.
export const savedStore = {
  /** Saved quotations without their details, most recently saved first. */
  async list() {
    return readAll()
      .sort((a, b) => b.updatedAt.localeCompare(a.updatedAt))
      .map(summary);
  },

  async get(id) {
    const row = readAll().find((r) => r.id === id);
    if (!row) throw new Error("This saved quotation no longer exists.");
    return row;
  },

  /** Saves `data` as a new quotation, or over the saved one with this `id`. */
  async save(data, id) {
    const list = readAll();
    const now = new Date().toISOString();
    const fields = {
      subject: (data.subject || "").trim(),
      customer: (data.to?.name || "").trim(),
      total: totalOf(data),
      data,
      updatedAt: now,
    };
    const i = id ? list.findIndex((r) => r.id === id) : -1;
    const row = i >= 0 ? { ...list[i], ...fields } : { id: newId(), createdAt: now, ...fields };
    if (i >= 0) list[i] = row;
    else list.push(row);
    writeAll(list);
    return row;
  },

  async remove(id) {
    writeAll(readAll().filter((r) => r.id !== id));
  },
};
