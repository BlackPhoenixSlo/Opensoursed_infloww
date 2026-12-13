"use client";


import { useQuery } from "@tanstack/react-query";

import { relay, type OFMessageTemplate, type RelayContext } from "@/lib/relay";
import { useCan } from "@/hooks/useCan";
import { readWithRid, type RidSink } from "@/lib/sendPerf";

export function useTemplates(accountId: string | null, onRead?: RidSink, enabled = true) {
  const allowed = useCan(accountId, "native_templates");
  return useQuery<OFMessageTemplate[]>({
    queryKey: ["templates", accountId],
    enabled: !!accountId && allowed && enabled,
    queryFn: async () => {
      const ctx: RelayContext = { accountId: accountId ?? undefined, rid: undefined };
      return readWithRid(onRead, ctx, () => relay.get<OFMessageTemplate[]>("/api/of/v2/messages/templates", ctx));
    },
    staleTime: 5 * 60 * 1000,
    refetchOnWindowFocus: false,
  });
}
