import type { MassPreset } from "@/components/compose/massMessageReducer";

import { SM_TRIGGERS } from "./smartMessagesControls";

export type MassMessageType = "priority" | "standard";

type CardTrigger = Extract<(typeof SM_TRIGGERS)[number], { card: object }>;
export type AutomatedMessageType = CardTrigger["label"];

export const AUTOMATED_MESSAGE_TYPES: readonly AutomatedMessageType[] = SM_TRIGGERS
  .filter((t): t is CardTrigger => t.card !== null)
  .map((t) => t.label);

export type NewMessageType = MassMessageType | AutomatedMessageType;

export const isAutomatedType = (t: NewMessageType): t is AutomatedMessageType =>
  t !== "priority" && t !== "standard";

export interface NewMessageView {
  type: NewMessageType | null;
  accountId: string | null;
  preset: MassPreset;
}

export type ViewAction =
  | { type: "next"; mode: NewMessageType; accountId: string | null; preset?: MassPreset }
  | { type: "switch"; to: NewMessageType; accountId: string | null }
  | { type: "account"; accountId: string | null }
  | { type: "close" };

export const initView: NewMessageView = { type: null, accountId: null, preset: {} };

export const viewTypes = (priorityAllowed: boolean): NewMessageType[] =>
  priorityAllowed ? ["priority", "standard", ...AUTOMATED_MESSAGE_TYPES] : ["standard"];

export function newMessageView(s: NewMessageView, a: ViewAction): NewMessageView {
  switch (a.type) {
    case "next":
      return { type: a.mode, accountId: a.accountId, preset: a.preset ?? {} };
    case "switch":
      if (!s.type || s.type === a.to) return s;
      return { type: a.to, accountId: a.accountId, preset: {} };
    case "account":
      if (!s.type || s.accountId === a.accountId) return s;
      return { ...s, accountId: a.accountId };
    case "close":
      return initView;
  }
}
