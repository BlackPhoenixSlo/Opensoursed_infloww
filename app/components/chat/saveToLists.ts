import type { ChatFolder } from "@/hooks/useChatFolders";
import type { OFListState } from "@/hooks/useOFUser";
import { AUTO_LISTS } from "@/lib/ofMirrorChatTools";
import { listSubline, type UserList } from "@/lib/ofMirrorDataLists";

interface RowState { on: boolean; pending: boolean; error: string | null }

export interface SaveToLists {
  q: string;
  searching: boolean;
  sorted: boolean;
  rows: Record<string, RowState>;
  created: { id: string; name: string }[];
  naming: boolean;
  name: string;
  creating: boolean;
  createError: string | null;
}

export type Action =
  | { type: "search" }
  | { type: "q"; q: string }
  | { type: "sort" }
  | { type: "toggle"; id: string; on: boolean }
  | { type: "saved"; id: string }
  | { type: "failed"; id: string; name: string; message: string }
  | { type: "naming" }
  | { type: "name"; name: string }
  | { type: "create" }
  | { type: "created"; id: string; name: string }
  | { type: "createFailed"; message: string };

export const INITIAL_SAVE_TO_LISTS: SaveToLists = {
  q: "", searching: false, sorted: false, rows: {}, created: [], naming: false, name: "", creating: false, createError: null,
};

export function saveToListsReducer(state: SaveToLists, action: Action): SaveToLists {
  switch (action.type) {
    case "search":
      return { ...state, searching: !state.searching, q: "" };
    case "q":
      return { ...state, q: action.q };
    case "sort":
      return { ...state, sorted: !state.sorted };
    case "toggle":
      return { ...state, rows: { ...state.rows, [action.id]: { on: action.on, pending: true, error: null } } };
    case "saved": {
      const r = state.rows[action.id];
      return r ? { ...state, rows: { ...state.rows, [action.id]: { ...r, pending: false } } } : state;
    }
    case "failed": {
      const on = !state.rows[action.id]?.on;
      const error = `Could not ${on ? "remove from" : "add to"} ${action.name}: ${action.message}`;
      return { ...state, rows: { ...state.rows, [action.id]: { on, pending: false, error } } };
    }
    case "naming":
      return { ...state, naming: true, createError: null };
    case "name":
      return { ...state, name: action.name };
    case "create":
      return { ...state, creating: true, createError: null };
    case "created":
      return {
        ...state, naming: false, name: "", creating: false,
        created: [...state.created, { id: action.id, name: action.name }],
        rows: { ...state.rows, [action.id]: { on: true, pending: true, error: null } },
      };
    case "createFailed":
      return { ...state, creating: false, createError: `Could not create ${state.name.trim()}: ${action.message}` };
  }
}

export const rowLocked = (l: OFListState) => AUTO_LISTS.has(l.type ?? "") || (!l.hasUser && !l.canAddUser);

export interface ListRow extends RowState { id: string; name: string; locked: boolean }

export function listRows(states: OFListState[], s: SaveToLists, folders: ChatFolder[] = []): ListRow[] {
  const base = states.map((l) => ({ id: String(l.id), name: l.name ?? String(l.id), on: !!l.hasUser, locked: rowLocked(l) }));
  const seen = new Set(base.map((r) => r.id));
  const addable = folders.filter((f) => f.canAddUsers && !seen.has(String(f.id)))
    .map((f) => ({ id: String(f.id), name: f.name ?? String(f.id), on: false, locked: AUTO_LISTS.has(f.type ?? "") }));
  for (const r of addable) seen.add(r.id);
  const all = [...base, ...addable, ...s.created.filter((c) => !seen.has(c.id)).map((c) => ({ ...c, on: true, locked: false }))]
    .map((r): ListRow => ({ ...r, ...(s.rows[r.id] ?? { pending: false, error: null }) }));
  const q = s.q.trim().toLowerCase();
  const shown = q ? all.filter((r) => r.name.toLowerCase().includes(q)) : all;
  return s.sorted ? shown.slice().sort((a, b) => a.name.localeCompare(b.name, undefined, { sensitivity: "base" })) : shown;
}

export const canCreate = (s: SaveToLists) => !!s.name.trim() && !s.creating;
export const buildPayload = (s: SaveToLists) => ({ name: s.name.trim() });

export function createdListId(
  made: { id?: number | string | null } | null | undefined, lists: { id: number | string; name?: string | null }[] | undefined,
  name: string, known: Set<string>,
): string | null {
  if (made?.id != null && made.id !== "") return String(made.id);
  const hit = (lists ?? []).filter((l) => l.name === name && !known.has(String(l.id))).at(-1);
  return hit ? String(hit.id) : null;
}

export function subline(id: string, lists: UserList[] | undefined): string | null {
  const l = lists?.find((x) => String(x.id) === id);
  return l ? listSubline(l).join(" · ") : null;
}

export function withMembership(states: OFListState[], id: string, name: string, on: boolean): OFListState[] {
  return states.some((l) => String(l.id) === id)
    ? states.map((l) => (String(l.id) === id ? { ...l, hasUser: on } : l))
    : [...states, { id, type: "custom", name, hasUser: on, canAddUser: true }];
}
