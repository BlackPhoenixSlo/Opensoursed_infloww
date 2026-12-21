import { queryOptions } from "@tanstack/react-query";

import type { FanId } from "@/lib/fanId";
import { relay, type OFChatItem } from "@/lib/relay";

export const chatDetailQuery = (aid: string, fanId: FanId) => queryOptions({
  queryKey: ["chat-detail", aid, fanId] as const,
  queryFn: ({ signal }) => relay.get<OFChatItem>(
    // The Money rail re-fires up to 12 per account on each SSE money event; 'user' priority would crowd out real clicks in the per-account lane.
    `/api/of/v2/chats/${fanId}`, { accountId: aid, priority: "background" }, signal,
  ),
  staleTime: 60_000,
  refetchOnWindowFocus: false,
});
