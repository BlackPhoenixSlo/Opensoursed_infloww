"use client";

import { useMassQueueProgress } from "@/hooks/useMassMessages";
import { lazyModule } from "@/lib/lazyModule";
import { useNoClickModule } from "@/lib/noClickModule";

export const massSendingListMod = lazyModule(() => import("./MassSendingCard"));

const RETRY_MS = 10_000;

export function MassSendingCards({ accountIds }: { accountIds: readonly string[] }) {
  const progress = useMassQueueProgress(accountIds);
  const list = useNoClickModule(massSendingListMod, "mass_sending_card", progress.sending.length > 0, false, RETRY_MS);
  return list ? <list.MassSendingCardList {...progress} /> : null;
}
