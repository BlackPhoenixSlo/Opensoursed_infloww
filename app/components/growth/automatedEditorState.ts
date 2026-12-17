import type { WiredTrigger } from "./AutomatedMessagesTab";

export type EditorTarget = { trigger?: WiredTrigger; accountId?: string; close?: true };

export type EditorPlace = { trigger: WiredTrigger; accountId: string | null };

export interface EditorState {
  trigger: WiredTrigger;
  accountId: string | null;
  edits: number;
  cleanAt: number;
  savingAt: number | null;
  savedAt: number | null;
  pendingSwitch: EditorTarget | null;
  discarded: EditorPlace | null;
  closed: boolean;
}

export type EditorAction =
  | { type: "touch" }
  | { type: "saveStart" }
  | { type: "saved" }
  | { type: "saveFailed" }
  | { type: "switch"; to: EditorTarget }
  | { type: "close" }
  | { type: "confirm" }
  | { type: "cancel" };

export const initAutomatedEditor = (trigger: WiredTrigger, accountId: string | null): EditorState => ({
  trigger, accountId, edits: 0, cleanAt: 0, savingAt: null, savedAt: null, pendingSwitch: null,
  discarded: null, closed: false,
});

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
      return { ...s, savingAt: s.edits };
    case "saved":
      return s.savingAt === null ? s : { ...s, cleanAt: s.savingAt, savedAt: s.savingAt, savingAt: null };
    case "saveFailed":
      return { ...s, savingAt: null, savedAt: null };
    case "switch":
      return s.savingAt !== null || !moves(s, a.to) ? s : leave(s, a.to);
    case "close":
      return leave(s, { close: true });
    case "confirm":
      return s.pendingSwitch ? apply(s, s.pendingSwitch) : s;
    case "cancel":
      return { ...s, pendingSwitch: null };
  }
}
