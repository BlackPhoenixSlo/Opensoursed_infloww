"use client";

import { useQuery } from "@tanstack/react-query";

import { readWithRid, type RidSink } from "@/lib/sendPerf";
import { relay, type RelayContext, type SavedReply } from "@/lib/relay";
import { SAVED_REPLIES_KEY } from "@/lib/savedRepliesKeys";

const KEY = SAVED_REPLIES_KEY;

interface ListResp {
  list: SavedReply[];
}

export function savedRepliesQuery(accountId: string | null, onRead?: RidSink) {
  return {
    queryKey: [KEY, accountId],
    queryFn: async () => {
      const path = `/admin/saved-replies?account_id=${encodeURIComponent(accountId ?? "")}`;
      const ctx: RelayContext = { rid: undefined };
      const resp = await readWithRid(onRead, ctx, () => relay.get<ListResp>(path, ctx));
      return resp.list ?? [];
    },
    staleTime: 5 * 60 * 1000,
  };
}

export function useSavedReplies(accountId: string | null, onRead?: RidSink, enabled = true) {
  return useQuery<SavedReply[]>({
    ...savedRepliesQuery(accountId, onRead),
    enabled: !!accountId && enabled,
    refetchOnWindowFocus: false,
  });
}
