export function newOpId(): string {
  if (typeof crypto.randomUUID === "function") return crypto.randomUUID();
  const b = crypto.getRandomValues(new Uint8Array(16));
  b[6] = (b[6] & 0x0f) | 0x40;
  b[8] = (b[8] & 0x3f) | 0x80;
  const h = Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("");
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
}

export function sendKey(...parts: unknown[]): string {
  return JSON.stringify(parts);
}

export type RetainedOps = Map<string, { opId: string; path: string }>;

export function sessionStore(): Storage | null {
  try {
    return typeof window === "undefined" ? null : window.sessionStorage;
  } catch {
    return null;
  }
}

const MAX_STORED_OPS = 200;
const TOO_MANY_PENDING = "Too many unresolved sends pending — check Unconfirmed Sends or clear drafts";
const fallbackSlots = new Map<string, Map<string, string>>();

function isExpiredOpError(e: unknown): boolean {
  const d = (e as { body?: { detail?: { error?: unknown } } } | null)?.body?.detail;
  return d?.error === "op_key_expired";
}

function readSlot(storage: Storage, slot: string): Record<string, string> {
  try {
    const raw = JSON.parse(storage.getItem(slot) || "null") as unknown;
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) return {};
    const rec = raw as Record<string, unknown>;
    if (typeof rec.key === "string" && typeof rec.opId === "string" && rec.opId) {
      return { [rec.key]: rec.opId };
    }
    const out: Record<string, string> = {};
    for (const [k, v] of Object.entries(rec)) {
      if (typeof v === "string" && v) out[k] = v;
    }
    return out;
  } catch {
    return {};
  }
}

function writeSlot(storage: Storage, slot: string, entries: Record<string, string>): boolean {
  const keys = Object.keys(entries);
  if (!keys.length) {
    try { storage.removeItem(slot); } catch {}
    return true;
  }
  try {
    storage.setItem(slot, JSON.stringify(entries));
    return true;
  } catch {
    return false;
  }
}

export function clearStoredOp(storage: Storage | null | undefined, slot: string | null, key: string): void {
  if (storage && slot) {
    const cur = readSlot(storage, slot);
    if (Object.hasOwn(cur, key)) {
      delete cur[key];
      writeSlot(storage, slot, cur);
    }
  }
  const memKey = slot ?? "__default__";
  const map = fallbackSlots.get(memKey);
  if (map?.has(key)) {
    map.delete(key);
    if (!map.size) fallbackSlots.delete(memKey);
  }
}

export async function withRetainedOp<T>(
  ref: { current: RetainedOps | null }, key: string, fn: (opId: string, path: string) => Promise<T>,
  path = "",
): Promise<T> {
  const ops = ref.current ??= new Map();
  const op = ops.get(key) ?? { opId: newOpId(), path };
  ops.set(key, op);
  try {
    const result = await fn(op.opId, op.path);
    if (ops.get(key) === op) ops.delete(key);
    return result;
  } catch (e) {
    if (isExpiredOpError(e) && ops.get(key) === op) ops.delete(key);
    throw e;
  }
}

export async function withStoredOp<T>(
  storage: Storage | null | undefined, slot: string | null, key: string, fn: (opId: string) => Promise<T>,
  opts?: { keepOnSuccess?: boolean },
): Promise<T> {
  const memKey = slot ?? "__default__";
  const mem = fallbackSlots.get(memKey);
  const stored = storage && slot ? readSlot(storage, slot) : {};
  let opId = stored[key] || mem?.get(key) || "";
  let inFallback = !storage || !slot || Boolean(mem?.has(key));
  if (!opId) {
    const count = Math.max(Object.keys(stored).length, mem?.size ?? 0);
    if (count >= MAX_STORED_OPS) throw new Error(TOO_MANY_PENDING);
    opId = newOpId();
    if (storage && slot) {
      inFallback = !writeSlot(storage, slot, { ...stored, [key]: opId });
    } else {
      inFallback = true;
    }
    if (inFallback) {
      const map = fallbackSlots.get(memKey) ?? new Map<string, string>();
      if (map.size >= MAX_STORED_OPS && !map.has(key)) throw new Error(TOO_MANY_PENDING);
      map.set(key, opId);
      fallbackSlots.set(memKey, map);
    }
  }
  const drop = () => {
    if (storage && slot) {
      const cur = readSlot(storage, slot);
      if (cur[key] === opId) {
        delete cur[key];
        writeSlot(storage, slot, cur);
      }
    }
    const map = fallbackSlots.get(memKey);
    if (map?.get(key) === opId) {
      map.delete(key);
      if (!map.size) fallbackSlots.delete(memKey);
    }
  };
  try {
    const result = await fn(opId);
    if (!opts?.keepOnSuccess) drop();
    return result;
  } catch (e) {
    if (isExpiredOpError(e)) drop();
    throw e;
  }
}
