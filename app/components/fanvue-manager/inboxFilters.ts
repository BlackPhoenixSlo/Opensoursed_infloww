import type { ChatsParams } from "@/lib/fanvueReads";
import { RelayError } from "@/lib/relay";

export interface InboxFilters {
  typed: string;
  query: string;
  unread: boolean;
  listId: string | null;
}

export type InboxAction =
  | { type: "type"; text: string }
  | { type: "settle" }
  | { type: "unread" }
  | { type: "list"; id: string }
  | { type: "listGone" };

export const INBOX_FILTERS: InboxFilters = { typed: "", query: "", unread: false, listId: null };

export function inboxFilters(state: InboxFilters, action: InboxAction): InboxFilters {
  switch (action.type) {
    case "type":
      return { ...state, typed: action.text };
    case "settle": {
      const query = state.typed.trim();
      return query === state.query ? state : { ...state, query };
    }
    case "unread":
      return { ...state, unread: !state.unread, listId: null };
    case "list":
      return { ...state, unread: false, listId: state.listId === action.id ? null : action.id };
    case "listGone":
      return state.listId === null ? state : { ...state, listId: null };
  }
}

export const isPlain = (s: InboxFilters): boolean => !s.unread && s.listId === null && s.query === "";

export function buildChatsParams(s: InboxFilters, limit: number): ChatsParams {
  return {
    limit,
    order: "recent",
    ...(s.unread ? { filter: "unread" } : {}),
    ...(s.listId !== null ? { list_id: s.listId } : {}),
    ...(s.query ? { query: s.query } : {}),
  };
}

export function emptyLine(s: InboxFilters): string {
  if (s.query) return "No chats match this search.";
  if (s.listId !== null) return "No chats in this list.";
  return s.unread ? "No unread chats." : "No chats yet.";
}

export function listGone(s: InboxFilters, err: unknown): boolean {
  if (s.listId === null || !(err instanceof RelayError)) return false;
  if (err.status === 404) return true;
  const detail = (err.body as { detail?: unknown } | null)?.detail;
  return err.status === 501 && typeof detail === "string" && !/^(platform_lacks|not_built):/.test(detail);
}
