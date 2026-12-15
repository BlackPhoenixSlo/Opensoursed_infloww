import type { InternalFolder } from "@/hooks/useInternalFolders";
import type { VaultMedia } from "@/lib/relay";

export const ALL = "all" as const;
export type OpenId = number | typeof ALL | null;
export type FolderType = "all" | "photo" | "video";

export type Dialog =
  | { kind: "create" }
  | { kind: "rename"; folderId: number }
  | { kind: "price"; folderId: number }
  | { kind: "target"; mode: "copy" | "move" };

export interface Notice { tone: "ok" | "err"; text: string }

export interface FoldersState {
  openId: OpenId;
  type: FolderType;
  draft: string;
  query: string;
  selectMode: boolean;
  selected: ReadonlyMap<number, VaultMedia>;
  dialog: Dialog | null;
  busy: string;
  notice: Notice | null;
}

export type Action =
  | { type: "open"; id: OpenId }
  | { type: "mediaType"; value: FolderType }
  | { type: "draft"; value: string }
  | { type: "query"; value: string }
  | { type: "toggleSelectMode" }
  | { type: "toggle"; media: VaultMedia }
  | { type: "selectAll"; media: readonly VaultMedia[] }
  | { type: "clearSelection" }
  | { type: "dialog"; dialog: Dialog | null }
  | { type: "start"; busy: string }
  | { type: "done"; text: string; keepSelection?: boolean; openId?: OpenId }
  | { type: "failed"; text: string }
  | { type: "dismissNotice" };

const NONE: ReadonlyMap<number, VaultMedia> = new Map();

export const INITIAL: FoldersState = {
  openId: null, type: "all", draft: "", query: "", selectMode: false, selected: NONE, dialog: null, busy: "", notice: null,
};

export function foldersReducer(state: FoldersState, action: Action): FoldersState {
  switch (action.type) {
    case "open":
      return action.id === state.openId ? state : { ...INITIAL, openId: action.id };
    case "mediaType":
      return action.value === state.type ? state : { ...state, type: action.value };
    case "draft":
      return { ...state, draft: action.value };
    case "query":
      return action.value === state.query ? state : { ...state, query: action.value, selected: NONE };
    case "toggleSelectMode":
      return { ...state, selectMode: !state.selectMode, selected: NONE };
    case "toggle": {
      const selected = new Map(state.selected);
      if (selected.has(action.media.id)) selected.delete(action.media.id);
      else selected.set(action.media.id, action.media);
      return { ...state, selectMode: true, selected };
    }
    case "selectAll":
      return { ...state, selectMode: true, selected: new Map(action.media.map((m) => [m.id, m])) };
    case "clearSelection":
      return state.selected.size === 0 ? state : { ...state, selected: NONE };
    case "dialog":
      return state.busy ? state : { ...state, dialog: action.dialog };
    case "start":
      return { ...state, busy: action.busy, notice: null };
    case "done": {
      const next = { ...state, busy: "", dialog: null, notice: { tone: "ok" as const, text: action.text } };
      if (action.openId !== undefined && action.openId !== state.openId) {
        return { ...INITIAL, openId: action.openId, notice: next.notice };
      }
      return action.keepSelection ? next : { ...next, selected: NONE };
    }
    case "failed":
      return { ...state, busy: "", notice: { tone: "err", text: action.text } };
    case "dismissNotice":
      return state.notice ? { ...state, notice: null } : state;
  }
}


export type FolderKind = InternalFolder["kind"];

export const SECTIONS: { kind: FolderKind; title: string; hint: string }[] = [
  { kind: "free", title: "Free content", hint: "Chosen by your agency. The AI cannot add items here." },
  { kind: "own", title: "Yours", hint: "Made or edited by you. Build AI folders never touches these." },
  { kind: "ai", title: "AI folders", hint: "Generated. Build AI folders rewrites them; editing one makes it yours." },
  { kind: "pack", title: "Feet pack", hint: "The Feet pack's rungs. Edits follow the pack's rules: photos only, the free rung only for a safe body." },
  { kind: "managed", title: "Managed", hint: "Filled automatically. View or copy items out; edits are managed automatically." },
];

export function sections(list: readonly InternalFolder[]) {
  return SECTIONS.map((s) => ({ ...s, folders: list.filter((f) => f.kind === s.kind) })).filter((s) => s.folders.length > 0);
}

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

export function countsText(f: Pick<InternalFolder, "items" | "photos" | "videos">): string {
  if (f.items === 0) return "empty";
  const parts = [f.photos > 0 ? plural(f.photos, "photo") : "", f.videos > 0 ? plural(f.videos, "video") : ""].filter(Boolean);
  const other = f.items - f.photos - f.videos;
  if (other > 0) parts.push(`${other} other`);
  return parts.join(" · ");
}

export function kindNote(kind: FolderKind): string {
  if (kind === "free") return "Anything you add here may be sent for free. Full AI uses only these items for free chat photos, previews and apology gifts. Remove an item to stop future free sends. An empty folder means no free attachments.";
  if (kind === "ai") return "Generated by Build AI folders. Edit it and it becomes yours: a rebuild then leaves it alone and makes a fresh AI copy beside it.";
  if (kind === "pack") return "A Feet pack rung: photos only, and filing a photo here takes it off the pack's other rungs. It keeps its name.";
  if (kind === "managed") return "Managed automatically. You can copy items to your own folders, but cannot rename, delete, or add/remove items here.";
  return "";
}

export function nameError(text: string, list: readonly InternalFolder[], folderId: number | null = null): string {
  const name = text.trim();
  if (!name) return "Name it first.";
  if (name.length > 120) return "120 characters at most.";
  if (list.some((f) => f.name === name && f.id !== folderId)) return "A folder with this name already exists.";
  return "";
}


export interface BarActions {
  add: boolean;
  remove: boolean;
  copy: boolean;
  move: boolean;
  reorder: boolean;
}

export function barActions(openId: OpenId, folderCount: number, filtered = false, readOnly = false): BarActions {
  if (openId === null) return { add: false, remove: false, copy: false, move: false, reorder: false };
  if (openId === ALL) return { add: folderCount > 0, remove: false, copy: false, move: false, reorder: false };
  if (readOnly) return { add: false, remove: false, copy: folderCount > 0, move: false, reorder: false };
  const others = folderCount > 1;
  return { add: false, remove: true, copy: others, move: others, reorder: !filtered };
}

export type ReorderDir = "first" | "earlier" | "later" | "last";

export function reorderTarget(
  items: readonly { id: number }[], selected: ReadonlySet<number>, dir: ReorderDir, hasMore: boolean,
): { ids: number[]; before: number | null } | null {
  const ids = items.filter((m) => selected.has(m.id)).map((m) => m.id);
  if (ids.length === 0) return null;
  const rest = items.filter((m) => !selected.has(m.id));
  const at = (i: number) => items.findIndex((m) => m.id === ids[i]);
  const firstAt = at(0);
  const lastAt = at(ids.length - 1);
  const contiguous = lastAt - firstAt + 1 === ids.length;
  if (dir === "first") {
    if (rest.length === 0 || (contiguous && firstAt === 0)) return null;
    return { ids, before: rest[0].id };
  }
  if (dir === "last") {
    if (!hasMore && (rest.length === 0 || (contiguous && lastAt === items.length - 1))) return null;
    return { ids, before: null };
  }
  if (dir === "earlier") {
    const prev = [...items.slice(0, firstAt)].reverse().find((m) => !selected.has(m.id));
    if (!prev) return contiguous ? null : { ids, before: rest[0]?.id ?? null };
    return { ids, before: prev.id };
  }
  const after = items.slice(lastAt + 1).filter((m) => !selected.has(m.id));
  if (after.length === 0) return contiguous || hasMore ? null : { ids, before: null };
  if (after.length === 1) return hasMore ? null : { ids, before: null };
  return { ids, before: after[1].id };
}


const idsOf = (selected: ReadonlyMap<number, VaultMedia>) => [...selected.keys()];

export function buildAdd(accountId: string, selected: ReadonlyMap<number, VaultMedia>, moveFrom: number | null) {
  return { account_id: accountId, media_ids: idsOf(selected), ...(moveFrom === null ? {} : { move_from: moveFrom }) };
}

export function buildRemove(accountId: string, selected: ReadonlyMap<number, VaultMedia>) {
  return { account_id: accountId, media_ids: idsOf(selected) };
}

export function buildReorder(accountId: string, target: { ids: number[]; before: number | null }) {
  return { account_id: accountId, media_ids: target.ids, before: target.before };
}

export function addedNote(res: { added: number; already: number }, name: string, moved: boolean): string {
  const verb = moved ? "Moved" : "Added";
  const tail = res.already > 0 ? ` · ${res.already} already there` : "";
  return `${verb} ${res.added} to ${name}${tail}`;
}

export function errorNote(message: string): string {
  const text = message.trim();
  return !text || text.startsWith("{") || text.startsWith("relay ") ? "Couldn't save that. Reload and try again." : text;
}
