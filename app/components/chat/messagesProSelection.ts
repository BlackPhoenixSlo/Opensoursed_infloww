import type { FanListSelection } from "@/components/chat/FanList";
import { sameUserId } from "@/lib/fanId";

export interface MessagesProPress {
  prev: FanListSelection | null;
  sel: FanListSelection;
  msg: string | null;
}

export interface MessagesProSelection {
  selected: FanListSelection | null;
  linkState: "settling" | "arrived" | null;
  press: MessagesProPress | null;
}

export type MessagesProSelectionAction =
  | { type: "select"; sel: FanListSelection }
  | { type: "press"; sel: FanListSelection; msg: string | null }
  | { type: "pressEnd"; commit: boolean }
  | { type: "scopeSettled" }
  | { type: "clear" };

export const initialMessagesProSelection = (linked: FanListSelection | null): MessagesProSelection =>
  ({ selected: linked, linkState: linked ? "settling" : null, press: null });

export function pressRevert({ press }: MessagesProSelection): MessagesProPress | null {
  if (!press) return null;
  const { prev, sel } = press;
  return prev && prev.accountId === sel.accountId && sameUserId(prev.fanId, sel.fanId) ? null : press;
}

export function messagesProSelectionReducer(
  state: MessagesProSelection, action: MessagesProSelectionAction,
): MessagesProSelection {
  switch (action.type) {
    case "select":
      return { selected: action.sel, linkState: null, press: null };
    case "press":
      return { selected: action.sel, linkState: null, press: { prev: state.selected, sel: action.sel, msg: action.msg } };
    case "pressEnd": {
      if (!state.press) return state;
      const back = action.commit ? null : pressRevert(state);
      if (!back) return { ...state, press: null };
      return back.prev ? { selected: back.prev, linkState: null, press: null } : initialMessagesProSelection(null);
    }
    case "scopeSettled":
      return state.linkState === "settling" ? { ...state, linkState: "arrived" } : state;
    case "clear":
      return state.selected === null ? state : initialMessagesProSelection(null);
  }
}
