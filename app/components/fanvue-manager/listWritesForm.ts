import { unconfirmedIds, sameUserId, type FanId } from "@/lib/fanId";
import { RelayError } from "@/lib/relay";
import { plainReason } from "@/lib/sendFailure";

export type NameDialog = { kind: "create" } | { kind: "rename"; id: number; was: string };

export interface ListsWrites {
  dialog: NameDialog | null;
  name: string;
  error: string | null;
  note: string | null;
}

export type ListsAction =
  | { type: "create" }
  | { type: "rename"; id: number; was: string }
  | { type: "edit"; name: string }
  | { type: "failed"; error: string }
  | { type: "close" }
  | { type: "done"; note: string | null };

export const LISTS_WRITES: ListsWrites = { dialog: null, name: "", error: null, note: null };

export function listsWrites(state: ListsWrites, action: ListsAction): ListsWrites {
  switch (action.type) {
    case "create":
      return { dialog: { kind: "create" }, name: "", error: null, note: null };
    case "rename":
      return { dialog: { kind: "rename", id: action.id, was: action.was }, name: action.was, error: null, note: null };
    case "edit":
      return { ...state, name: action.name, error: null };
    case "failed":
      return { ...state, error: action.error };
    case "close":
      return { ...state, dialog: null, name: "", error: null };
    case "done":
      return { dialog: null, name: "", error: null, note: action.note };
  }
}

export function canSubmitName(s: ListsWrites): boolean {
  const name = s.name.trim();
  if (!s.dialog || !name) return false;
  return s.dialog.kind === "create" || name !== s.dialog.was.trim();
}

export type NameWrite = { kind: "create"; name: string } | { kind: "rename"; id: number; name: string };

export function buildNameWrite(s: ListsWrites): NameWrite | null {
  if (!canSubmitName(s) || !s.dialog) return null;
  const name = s.name.trim();
  return s.dialog.kind === "create" ? { kind: "create", name } : { kind: "rename", id: s.dialog.id, name };
}

export interface MembersWrites {
  adding: boolean;
  picked: FanId[];
  error: string | null;
  note: string | null;
}

export type MembersAction =
  | { type: "add" }
  | { type: "toggle"; id: FanId }
  | { type: "failed"; error: string }
  | { type: "close" }
  | { type: "done"; note: string | null };

export const MEMBERS_WRITES: MembersWrites = { adding: false, picked: [], error: null, note: null };

export function membersWrites(state: MembersWrites, action: MembersAction): MembersWrites {
  switch (action.type) {
    case "add":
      return { adding: true, picked: [], error: null, note: null };
    case "toggle": {
      const on = state.picked.some((p) => sameUserId(p, action.id));
      return { ...state, error: null, picked: on ? state.picked.filter((p) => !sameUserId(p, action.id)) : [...state.picked, action.id] };
    }
    case "failed":
      return { ...state, error: action.error };
    case "close":
      return { ...state, adding: false, picked: [], error: null };
    case "done":
      return { adding: false, picked: [], error: null, note: action.note };
  }
}

export const canSubmitAdd = (s: MembersWrites): boolean => s.adding && s.picked.length > 0;

export const buildAddPayload = (listId: string, picked: readonly FanId[]): Record<string, FanId[]> => ({ [listId]: [...picked] });

const fans = (n: number) => `${n} ${n === 1 ? "fan" : "fans"}`;

export function addedNote(out: Record<string, FanId[]> | null | undefined, listId: string, picked: readonly FanId[]): string {
  const missed = unconfirmedIds(out, listId, picked) ?? [];
  const n = picked.length;
  return missed.length === 0 ? `Added ${fans(n)}` : `Added ${n - missed.length} of ${n}; ${missed.length} not confirmed`;
}

export function writeError(e: unknown): string {
  const status = e instanceof RelayError ? e.status : undefined;
  const msg = e instanceof Error && e.message && e.message !== `relay ${status}` ? e.message : undefined;
  return plainReason(msg, status, "Fanvue") ?? "Something went wrong. Try again.";
}
