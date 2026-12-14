import { aOrAn } from "@/lib/platform";
import type { FanId } from "@/lib/fanId";

// Mirrors vault_tags.FOLDER_MAX_ITEMS.
export const TAG_FOLDER_MAX = 5000;

export interface SavedTagFolder {
  folderId: number;
  name: string;
  items: number;
}

export type PublishState =
  | { step: "idle" }
  | { step: "confirm" }
  | { step: "publishing" }
  | { step: "done"; text: string }
  | { step: "failed"; text: string };

export interface TagFolderForm {
  open: boolean;
  name: string | null;
  saving: boolean;
  error: string | null;
  saved: SavedTagFolder | null;
  publish: PublishState;
}

export type TagFolderAction =
  | { type: "open" }
  | { type: "close" }
  | { type: "name"; value: string }
  | { type: "start" }
  | { type: "done"; folder: SavedTagFolder }
  | { type: "failed"; text: string }
  | { type: "dismiss" }
  | { type: "publishAsk" }
  | { type: "publishCancel" }
  | { type: "publishStart" }
  | { type: "publishDone"; text: string }
  | { type: "publishFailed"; text: string };

const IDLE: PublishState = { step: "idle" };

export const INITIAL_TAG_FOLDER_FORM: TagFolderForm = {
  open: false, name: null, saving: false, error: null, saved: null, publish: IDLE,
};

const publishing = (s: TagFolderForm) => s.publish.step === "publishing";

export function tagFolderFormReducer(state: TagFolderForm, action: TagFolderAction): TagFolderForm {
  switch (action.type) {
    case "open":
      return state.open ? state : { ...state, open: true, error: null };
    case "close":
      return state.saving ? state : { ...state, open: false, name: null, error: null };
    case "name":
      return { ...state, name: action.value };
    case "start":
      return state.saving || publishing(state) ? state : { ...state, saving: true, error: null };
    case "done":
      return { ...INITIAL_TAG_FOLDER_FORM, saved: action.folder };
    case "failed":
      return { ...state, saving: false, error: action.text };
    case "dismiss":
      return publishing(state) || !state.saved ? state : { ...state, saved: null, publish: IDLE };
    case "publishAsk":
      return state.saved && (state.publish.step === "idle" || state.publish.step === "failed")
        ? { ...state, publish: { step: "confirm" } } : state;
    case "publishCancel":
      return state.publish.step === "confirm" ? { ...state, publish: IDLE } : state;
    case "publishStart":
      return state.publish.step === "confirm" ? { ...state, publish: { step: "publishing" } } : state;
    case "publishDone":
      return publishing(state) ? { ...state, publish: { step: "done", text: action.text } } : state;
    case "publishFailed":
      return publishing(state) ? { ...state, publish: { step: "failed", text: action.text } } : state;
  }
}

export function defaultFolderName(tags: readonly string[]): string {
  return tags.join(" + ").slice(0, 120);
}

export function folderName(s: TagFolderForm, tags: readonly string[]): string {
  return s.name ?? defaultFolderName(tags);
}

export function capText(total: number): string | null {
  return total > TAG_FOLDER_MAX
    ? `${total.toLocaleString("en-US")} items match; a saved folder holds at most ${TAG_FOLDER_MAX.toLocaleString("en-US")}. Pick another chip or filter to narrow it.`
    : null;
}

export function canSubmit(s: TagFolderForm, tags: readonly string[], total: number | null): boolean {
  return s.open && !s.saving && tags.length > 0 && total != null && total > 0 && total <= TAG_FOLDER_MAX
    && folderName(s, tags).trim().length > 0;
}

export interface TagFolderView {
  accountId: string;
  tags: readonly string[];
  type: string;
  query: string;
  ofFolderId: FanId | null;
  aiMedia?: boolean;
}

export interface TagFolderPayload {
  account_id: string;
  name: string;
  tags: string[];
  type: string;
  query: string;
  of_folder_id: FanId | null;
  ai_media?: true;
}

export function buildPayload(s: TagFolderForm, v: TagFolderView): TagFolderPayload {
  return {
    account_id: v.accountId,
    name: folderName(s, v.tags).trim(),
    tags: [...v.tags],
    type: v.type,
    query: v.query,
    of_folder_id: v.ofFolderId,
    ...(v.aiMedia ? { ai_media: true as const } : {}),
  };
}

const items = (n: number) => `${n.toLocaleString("en-US")} item${n === 1 ? "" : "s"}`;

export function savedText(f: SavedTagFolder): string {
  return `Saved locally · ${f.name} · ${items(f.items)}`;
}

export const publishTitle = (platform: string) => `Publish to ${platform}?`;

export function publishQuestion(f: SavedTagFolder, platform: string): string {
  return `Publish "${f.name}" to ${platform}? This creates ${aOrAn(platform)} vault folder and adds all ${items(f.items)} to it. Removing items later does not remove them on ${platform}.`;
}

export function publishedText(r: { pushed: number }, platform: string): string {
  return `Published to ${platform} · ${items(r.pushed)}`;
}
