import type { MassPreset } from "@/components/compose/massMessageReducer";

export type NewMessageType = "priority" | "standard";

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
  priorityAllowed ? ["priority", "standard"] : ["standard"];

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
