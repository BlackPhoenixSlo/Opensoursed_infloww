"use client";


import { keepPreviousData, useInfiniteQuery } from "@tanstack/react-query";

import { type FanId } from "@/lib/fanId";
import { fanChatMediaQuery, type FanChatMediaOpts } from "@/hooks/fanChatMediaQuery";
import { useCan } from "@/hooks/useCan";

export type { ChatMediaKind, FanChatMediaItem, FanChatMediaPage } from "@/hooks/fanChatMediaQuery";

export function useFanChatMedia(
  accountId: string | null,
  fanId: FanId | null,
  { enabled = true, ...opts }: FanChatMediaOpts & { enabled?: boolean } = {},
) {
  const allowed = useCan(accountId, "chat_media");
  return useInfiniteQuery({
    ...fanChatMediaQuery(accountId, fanId, opts),
    enabled: enabled && !!accountId && fanId != null && allowed,
    refetchOnWindowFocus: false,
    placeholderData: keepPreviousData,
  });
}
