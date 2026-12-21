import { RelayError } from "@/lib/relay";
import { sameUserId, type FanId } from "@/lib/fanId";

import { writeError } from "./listWritesForm";

export const FOLDER_NAME_MAX = 120;

export type FolderDialog = { kind: "create" } | { kind: "rename"; id: FanId; was: string } | { kind: "add" };

export type UploadRow = { key: string; name: string; status: "uploading" | "done" | "failed"; error?: string };

export interface VaultWrites {
  folder: FanId | null;
  selecting: boolean;
  picked: FanId[];
  dialog: FolderDialog | null;
  name: string;
  target: FanId | null;
  error: string | null;
  note: string | null;
  uploads: UploadRow[];
}

export type VaultWritesAction =
  | { type: "folder"; id: FanId | null }
  | { type: "selecting"; on: boolean }
  | { type: "toggle"; id: FanId }
  | { type: "create" }
  | { type: "rename"; id: FanId; was: string }
  | { type: "addTo" }
  | { type: "edit"; name: string }
  | { type: "target"; id: FanId }
  | { type: "failed"; error: string }
  | { type: "close" }
  | { type: "done"; note: string | null }
  | { type: "deleted"; id: FanId; note: string }
  | { type: "moved"; note: string }
  | { type: "kept"; picked: FanId[]; note: string }
  | { type: "note"; note: string }
  | { type: "uploadStart"; rows: { key: string; name: string }[] }
  | { type: "uploadDone"; key: string }
  | { type: "uploadFailed"; key: string; error: string };

export const VAULT_WRITES: VaultWrites = {
  folder: null, selecting: false, picked: [], dialog: null, name: "", target: null, error: null, note: null, uploads: [],
};

const closed = { dialog: null, name: "", target: null, error: null } as const;

const setUpload = (rows: UploadRow[], key: string, patch: Partial<UploadRow>) =>
  rows.map((r) => (r.key === key ? { ...r, ...patch } : r));

export function vaultWrites(state: VaultWrites, action: VaultWritesAction): VaultWrites {
  switch (action.type) {
    case "folder":
      return sameUserId(state.folder, action.id) || (state.folder === null && action.id === null)
        ? state : { ...state, folder: action.id, picked: [] };
    case "selecting":
      return { ...state, selecting: action.on, picked: [] };
    case "toggle":
      return {
        ...state,
        picked: state.picked.includes(action.id) ? state.picked.filter((p) => p !== action.id) : [...state.picked, action.id],
      };
    case "create":
      return { ...state, ...closed, dialog: { kind: "create" }, note: null };
    case "rename":
      return { ...state, ...closed, dialog: { kind: "rename", id: action.id, was: action.was }, name: action.was, note: null };
    case "addTo":
      return { ...state, ...closed, dialog: { kind: "add" }, note: null };
    case "edit":
      return { ...state, name: action.name, error: null };
    case "target":
      return { ...state, target: action.id, error: null };
    case "failed":
      return { ...state, error: action.error };
    case "close":
      return { ...state, ...closed };
    case "done":
      return { ...state, ...closed, note: action.note };
    case "deleted":
      return {
        ...state, ...closed, note: action.note,
        ...(sameUserId(state.folder, action.id) ? { folder: null, picked: [] } : {}),
      };
    case "moved":
      return { ...state, ...closed, selecting: false, picked: [], note: action.note };
    case "kept":
      return { ...state, ...closed, selecting: true, picked: action.picked, note: action.note };
    case "note":
      return { ...state, note: action.note };
    case "uploadStart": {
      const busy = state.uploads.filter((u) => u.status === "uploading");
      return { ...state, note: null, uploads: [...busy, ...action.rows.map((r): UploadRow => ({ ...r, status: "uploading" }))] };
    }
    case "uploadDone":
      return { ...state, uploads: setUpload(state.uploads, action.key, { status: "done" }) };
    case "uploadFailed":
      return { ...state, uploads: setUpload(state.uploads, action.key, { status: "failed", error: action.error }) };
  }
}

export const uploading = (s: VaultWrites): boolean => s.uploads.some((u) => u.status === "uploading");

type Named = { id: FanId; name: string };

const sameName = (a: string, b: string) => a.trim().toLowerCase() === b.trim().toLowerCase();

export function canSubmitName(s: VaultWrites, folders: readonly Named[]): boolean {
  const d = s.dialog;
  const name = s.name.trim();
  if (!d || d.kind === "add" || !name || name.length > FOLDER_NAME_MAX) return false;
  if (d.kind === "rename" && name === d.was.trim()) return false;
  return !folders.some((f) => !(d.kind === "rename" && sameUserId(f.id, d.id)) && sameName(f.name, name));
}

export type FolderNameWrite = { kind: "create"; name: string } | { kind: "rename"; id: FanId; name: string };

export function buildNameWrite(s: VaultWrites, folders: readonly Named[]): FolderNameWrite | null {
  if (!canSubmitName(s, folders) || !s.dialog || s.dialog.kind === "add") return null;
  const name = s.name.trim();
  return s.dialog.kind === "create" ? { kind: "create", name } : { kind: "rename", id: s.dialog.id, name };
}

export type MediaWrite = { listId: FanId; mediaIds: FanId[] };

export const canSubmitAdd = (s: VaultWrites): boolean =>
  s.dialog?.kind === "add" && s.target !== null && s.picked.length > 0 && !sameUserId(s.target, s.folder);

export const buildAddPayload = (s: VaultWrites): MediaWrite | null =>
  canSubmitAdd(s) && s.target !== null ? { listId: s.target, mediaIds: [...s.picked] } : null;

export const canRemove = (s: VaultWrites): boolean => s.folder !== null && s.picked.length > 0;

export const buildRemovePayload = (s: VaultWrites): MediaWrite | null =>
  canRemove(s) && s.folder !== null ? { listId: s.folder, mediaIds: [...s.picked] } : null;

export const items = (n: number) => `${n} ${n === 1 ? "item" : "items"}`;

export type MediaMove = { add: MediaWrite; remove: MediaWrite | null };

export type MoveDone =
  | { kind: "added"; added?: number }
  | { kind: "checkFailed"; error: string }
  | { kind: "checked"; landed: FanId[]; removeError?: string };

export function moveOutcome(x: MediaMove, done: MoveDone, to: string, from: string): VaultWritesAction {
  const n = x.add.mediaIds.length;
  const picked = x.remove?.mediaIds ?? x.add.mediaIds;
  switch (done.kind) {
    case "added":
      return { type: "moved", note: addedNote(done.added, n, to) };
    case "checkFailed":
      return { type: "kept", picked, note: `Added to "${to}", but couldn't check it, so nothing left "${from}": ${done.error}` };
    case "checked": {
      const { landed, removeError } = done;
      const missed = picked.filter((id) => !landed.some((l) => sameUserId(l, id)));
      const lost = missed.length ? ` ${items(missed.length)} didn't reach it.` : "";
      if (removeError !== undefined) {
        return { type: "kept", picked: landed, note: `Added ${items(landed.length)} to "${to}", but couldn't take them out of "${from}": ${removeError}.${lost}` };
      }
      if (missed.length === 0) return { type: "moved", note: `Moved ${items(n)} to "${to}"` };
      return { type: "kept", picked: missed, note: `Moved ${landed.length} of ${n} to "${to}".${lost} They stay in "${from}".` };
    }
  }
}

export const uploadedIds = (media: readonly { id: number }[][]): number[] => media.flat().map((m) => m.id);

export const addedNote = (added: number | undefined, sent: number, folder: string): string =>
  `Added ${items(typeof added === "number" ? added : sent)} to "${folder}"`;

export function uploadNote(ok: number, failed: number, folder: string | null, add: { added?: number } | { error: string } | null): string {
  if (ok === 0) return "Upload failed";
  const done = failed ? `Uploaded ${ok} of ${ok + failed}` : `Uploaded ${items(ok)}`;
  if (!add || folder === null) return done;
  if ("error" in add) return `${done}. Couldn't add to the folder: ${add.error}`;
  return `${done}. ${addedNote(add.added, ok, folder)}`;
}

const NOT_IN_MIRROR = "the vault list hasn't picked up this media yet";

export function folderError(e: unknown): string {
  const detail = e instanceof RelayError ? (e.body as { detail?: { error?: unknown } } | null)?.detail : undefined;
  if (detail && typeof detail === "object" && detail.error === "not_in_mirror") return NOT_IN_MIRROR;
  return writeError(e);
}
