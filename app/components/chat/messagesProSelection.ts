import type { FanListSelection } from "@/components/chat/FanList";

export interface MessagesProSelection {
  selected: FanListSelection | null;
  linkState: "settling" | "arrived" | null;
}

export type MessagesProSelectionAction =
  | { type: "select"; sel: FanListSelection }
  | { type: "scopeSettled" }
  | { type: "clear" };

export const initialMessagesProSelection = (linked: FanListSelection | null): MessagesProSelection =>
  ({ selected: linked, linkState: linked ? "settling" : null });

export function messagesProSelectionReducer(
  state: MessagesProSelection, action: MessagesProSelectionAction,
): MessagesProSelection {
  switch (action.type) {
    case "select":
      return { selected: action.sel, linkState: null };
    case "scopeSettled":
      return state.linkState === "settling" ? { ...state, linkState: "arrived" } : state;
    case "clear":
      return state.selected === null ? state : initialMessagesProSelection(null);
  }
}
