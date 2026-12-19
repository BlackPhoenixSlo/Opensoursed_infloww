import type { MassPreset } from "@/components/compose/massMessageReducer";

import { SM_TRIGGERS } from "./smartMessagesControls";

export type MassMessageType = "priority" | "standard";

export const AUTOMATED_MESSAGE_TYPES = [
  SM_TRIGGERS[0].label,
  SM_TRIGGERS[1].label,
  SM_TRIGGERS[2].label,
  SM_TRIGGERS[3].label,
  SM_TRIGGERS[4].label,
  SM_TRIGGERS[5].label,
  SM_TRIGGERS[6].label,
] as const;

export type AutomatedMessageType = (typeof AUTOMATED_MESSAGE_TYPES)[number];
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
    case "close":
      return initView;
  }
}
