"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";

import { relay, type SavedReply } from "@/lib/relay";
import { refreshScripts, SAVED_REPLIES_KEY } from "@/lib/savedRepliesKeys";

const KEY = SAVED_REPLIES_KEY;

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
