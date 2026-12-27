"use client";

import { type QueryClient, type QueryFilters, type QueryKey, useMutation, useQueryClient } from "@tanstack/react-query";

import { relay, type SavedReply } from "@/lib/relay";
import { SAVED_REPLIES_KEY } from "@/lib/savedRepliesKeys";

const KEY = SAVED_REPLIES_KEY;

export const OVERVIEW_KEY = [KEY, "overview"] as const;

// TanStack joins an in-flight read that has no data yet instead of refetching, so cancel first.
export const supersede = (qc: QueryClient, filters: QueryFilters) =>
  qc.cancelQueries(filters).then(() => qc.invalidateQueries(filters));

export function refreshScripts(qc: QueryClient, scope: QueryKey) {
  void supersede(qc, { queryKey: OVERVIEW_KEY, exact: true });
  const isStats = ({ queryKey }: { queryKey: QueryKey }) => queryKey.length === 3 && queryKey[2] === "stats";
  void supersede(qc, { queryKey: scope, predicate: isStats });
  return supersede(qc, {
    queryKey: scope,
    predicate: (query) => query.queryKey[1] !== OVERVIEW_KEY[1] && !isStats(query),
  });
}

export interface SavedReplyDraft {
  title?: string | null;
  text: string;
  price?: number;
  lockedText?: boolean;
  media?: SavedReply["media"];
  taggedUsers?: number[];
  previews?: number[];
  gifId?: string | null;
  gifUrl?: string | null;
  scriptId?: string | null;
  scriptStep?: number | null;
  tags?: string[];
  notes?: string | null;
}

export function toWire(d: SavedReplyDraft) {
  return {
    title: d.title ?? null,
    text: d.text,
    price: d.price ?? 0,
    locked_text: d.lockedText ?? false,
    media: d.media ?? [],
    tagged_users: d.taggedUsers ?? [],
    previews: d.previews ?? [],
    gif_id: d.gifId ?? null,
    gif_url: d.gifUrl ?? null,
    script_id: d.scriptId ?? null,
    script_step: d.scriptStep ?? null,
    tags: d.tags ?? [],
    notes: d.notes ?? "",
  };
}

export function useCreateSavedReply(accountId: string | null) {
  const qc = useQueryClient();
  return useMutation<SavedReply, Error, SavedReplyDraft>({
    mutationFn: (draft) =>
      relay.post<SavedReply>(
        `/admin/saved-replies?account_id=${encodeURIComponent(accountId ?? "")}`,
        toWire(draft),
      ),
    onSuccess: () => refreshScripts(qc, [KEY, accountId]),
  });
}
