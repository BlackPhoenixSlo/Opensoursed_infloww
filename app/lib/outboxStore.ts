import type { OutboxRow } from "@/lib/outbox";

export interface OutboxRequest {
  accountId: string;
  fanId: string;
  employeeId: number | null;
  agency: string | null;
  body: string;
}

export type StoredRow = OutboxRow & { request: OutboxRequest; error?: { status: number; body: unknown } };
export type EndedRow = Pick<OutboxRow, "opId" | "status" | "createdAt">;
export type AnyRow = StoredRow | EndedRow;
export const hasRequest = (r: AnyRow): r is StoredRow => "request" in r && !!r.request;

const DB_NAME = "oi-outbox";
const STORE = "rows";

let dbPromise: Promise<IDBDatabase> | null = null;
function openDb(): Promise<IDBDatabase> {
  dbPromise ??= new Promise((resolve, reject) => {
    const req = indexedDB.open(DB_NAME, 1);
    req.onupgradeneeded = () => req.result.createObjectStore(STORE, { keyPath: "opId" });
    req.onsuccess = () => {
      req.result.onclose = () => { dbPromise = null; };
      resolve(req.result);
    };
    req.onerror = () => { dbPromise = null; reject(req.error); };
  });
  return dbPromise;
}

async function run<T>(mode: IDBTransactionMode, op: (s: IDBObjectStore) => IDBRequest<T>): Promise<T> {
  const db = await openDb();
  return new Promise((resolve, reject) => {
    const tx = db.transaction(STORE, mode);
    const req = op(tx.objectStore(STORE));
    tx.oncomplete = () => resolve(req.result);
    tx.onerror = tx.onabort = () => reject(tx.error ?? req.error);
  });
}

export const outboxStore = {
  all: () => run<AnyRow[]>("readonly", (s) => s.getAll() as IDBRequest<AnyRow[]>),
  get: (opId: string) => run<AnyRow | undefined>("readonly", (s) => s.get(opId) as IDBRequest<AnyRow | undefined>),
  put: (row: AnyRow) => run("readwrite", (s) => s.put(row)).then(() => undefined),
  delete: (opId: string) => run("readwrite", (s) => s.delete(opId)).then(() => undefined),
};
