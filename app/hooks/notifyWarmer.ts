import type { QueryClient } from "@tanstack/react-query";

import type { FanId } from "@/lib/fanId";
import { addClaim, admitBurst, notifyWarmAction, warmClaimKey, type BurstLog } from "@/lib/notifyWarm";
import { newestThumbs, preloadImages } from "@/lib/ofMedia";
import type { OFMessage } from "@/lib/relay";
import { warmThread } from "./useChatMessages";

export interface Notified {
  accountId: string;
  fanId: FanId;
  msg: { id: OFMessage["id"]; media?: OFMessage["media"] };
  patchedIn?: boolean;
}

const warmers = new WeakMap<QueryClient, (n: Notified) => void>();

export function notifyWarmer(qc: QueryClient): (n: Notified) => void {
  let warm = warmers.get(qc);
  if (!warm) {
    warm = makeWarmer(qc);
    warmers.set(qc, warm);
  }
  return warm;
}

function makeWarmer(qc: QueryClient): (n: Notified) => void {
  let burst: BurstLog = new Map();
  const claims = new Set<string>();
  return ({ accountId, fanId, msg, patchedIn }) => {
    const thread = qc.getQueryCache().find<OFMessage[]>({ queryKey: ["messages", accountId, fanId], exact: true });
    const thumbs = newestThumbs([msg], accountId, 6);
    const key = warmClaimKey(accountId, fanId, msg.id);
    const action = notifyWarmAction({
      hidden: document.hidden,
      open: (thread?.getObserversCount() ?? 0) > 0,
      busy: thread?.state.fetchStatus === "fetching",
      cached: !!thread?.state.data && (patchedIn || thread.state.data.some((m) => String(m.id) === String(msg.id))),
      failed: thread?.state.status === "error",
      thumbs: thumbs.length > 0,
      claimed: claims.has(key),
    });
    if (action === "thumbs") preloadImages(thumbs);
    if (action !== "read") return;
    const r = admitBurst(burst, accountId, String(fanId), Date.now());
    burst = r.log;
    if (!r.admitted) return;
    addClaim(claims, key);
    if (thread?.state.data) void qc.invalidateQueries({ queryKey: thread.queryKey, exact: true, refetchType: "none" });
    void warmThread(qc, accountId, fanId);
  };
}
