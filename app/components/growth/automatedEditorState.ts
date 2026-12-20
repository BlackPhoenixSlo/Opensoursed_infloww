import type { WiredTrigger } from "./AutomatedMessagesTab";
import type { NewMessageType } from "./newMessageView";

export type EditorTarget = { trigger?: WiredTrigger; accountId?: string; close?: true };

export type EditorPlace = { trigger: WiredTrigger; accountId: string | null };

export type EditorRun = "save" | "publish" | "turnOff";

export type EditorLeave = { to: NewMessageType; accountId: string | null };

export interface EditorState {
  trigger: WiredTrigger;
  accountId: string | null;
  edits: number;
  cleanAt: number;
  savingAt: number | null;
  running: EditorRun | null;
  savedAt: number | null;
  savedTime: number | null;
  pendingSwitch: EditorTarget | null;
  discarded: EditorPlace | null;
  closed: boolean;
  leavingTo: EditorLeave | null;
}

export type EditorAction =
  | { type: "touch" }
  | { type: "saveStart"; run: EditorRun }
  | { type: "saved"; at?: number }
  | { type: "saveFailed" }
  | { type: "switch"; to: EditorTarget }
  | { type: "close" }
  | { type: "navAway"; to: EditorLeave }
  | { type: "confirm" }
  | { type: "cancel" };

export const initAutomatedEditor = (trigger: WiredTrigger, accountId: string | null): EditorState => ({
  trigger, accountId, edits: 0, cleanAt: 0, savingAt: null, running: null, savedAt: null, savedTime: null, pendingSwitch: null,
  discarded: null, closed: false, leavingTo: null,
});

export function formatSavedAt(ms: number, timeZone: string | null): string {
  return new Date(ms).toLocaleString("en-US", {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
    timeZone: timeZone ?? undefined,
  });
}

export const isDirty = (s: EditorState) => s.edits !== s.cleanAt;

export const showSaved = (s: EditorState) => s.savedAt === s.edits;

const moves = (s: EditorState, to: EditorTarget) =>
  !!to.close || (to.trigger !== undefined && to.trigger !== s.trigger) || (to.accountId !== undefined && to.accountId !== s.accountId);

const apply = (s: EditorState, to: EditorTarget): EditorState => {
  const discarded = isDirty(s) ? { trigger: s.trigger, accountId: s.accountId } : null;
  if (to.close) return { ...s, pendingSwitch: null, closed: true, discarded };
  return { ...initAutomatedEditor(to.trigger ?? s.trigger, to.accountId ?? s.accountId), discarded };
};

const leave = (s: EditorState, to: EditorTarget): EditorState =>
  isDirty(s) ? { ...s, pendingSwitch: to } : apply(s, to);

export function automatedEditorReducer(s: EditorState, a: EditorAction): EditorState {
  switch (a.type) {
    case "touch":
      return { ...s, edits: s.edits + 1 };
    case "saveStart":
      return { ...s, savingAt: s.edits, running: a.run };
    case "saved":
      if (s.savingAt === null) return s;
      return s.running === "turnOff"
        ? { ...s, savingAt: null, running: null }
        : { ...s, cleanAt: s.savingAt, savedAt: s.savingAt, savedTime: a.at ?? null, savingAt: null, running: null };
    case "saveFailed":
      return { ...s, savingAt: null, running: null, savedAt: null, savedTime: null };
    case "switch":
      return s.savingAt !== null || !moves(s, a.to) ? s : leave(s, a.to);
    case "close":
      return s.savingAt !== null ? s : leave(s, { close: true });
    case "navAway":
      return { ...s, leavingTo: a.to, discarded: isDirty(s) && a.to.accountId ? { trigger: s.trigger, accountId: a.to.accountId } : s.discarded };
    case "confirm":
      return s.pendingSwitch ? apply(s, s.pendingSwitch) : s;
    case "cancel":
      return { ...s, pendingSwitch: null };
  }
}
