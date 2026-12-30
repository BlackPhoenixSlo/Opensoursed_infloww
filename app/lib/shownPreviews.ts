import type { QueryClient } from "@tanstack/react-query";

import { revokePreviews } from "@/lib/blobPreviews";
import type { OFMessage } from "@/lib/relay";

const mediaUrls = (m: OFMessage): string[] =>
  (m.media ?? []).flatMap((x) => [x.files?.thumb?.url, x.files?.source?.url]).filter((u): u is string => !!u);

interface Shown {
  hash: string;
  id: string;
}

export function shownPreviews(qc: QueryClient, tempId: number): Map<string, Shown> {
  const shown = new Map<string, Shown>();
  for (const q of qc.getQueryCache().findAll({ queryKey: ["messages"] })) {
    const thread = q.state.data as OFMessage[] | undefined;
    if (!Array.isArray(thread)) continue;
    for (const m of thread) {
      if (m._tempId === tempId) for (const url of mediaUrls(m)) shown.set(url, { hash: q.queryHash, id: String(m.id) });
    }
  }
  return shown;
}

const waiting = new WeakMap<QueryClient, Map<string, Shown>>();

export function revokeOnceReplaced(qc: QueryClient, shown: ReadonlyMap<string, Shown>): void {
  const blobs = [...shown].filter(([url]) => url.startsWith("blob:"));
  if (blobs.length === 0) return;
  const running = waiting.get(qc);
  const held = running ?? new Map<string, Shown>();
  for (const [url, at] of blobs) held.set(url, at);
  if (running) return;
  waiting.set(qc, held);
  const stop = qc.getQueryCache().subscribe((e) => {
    if (e.type !== "removed" && !(e.type === "updated" && e.action.type === "success")) return;
    const mine = [...held].filter(([, at]) => at.hash === e.query.queryHash);
    if (mine.length === 0) return;
    const thread = e.type === "removed" ? undefined : e.query.state.data as OFMessage[] | undefined;
    const urls = new Map((thread ?? []).map((m) => [String(m.id), mediaUrls(m)]));
    const gone = mine.filter(([url, { id }]) => e.type === "removed" || urls.get(id)?.includes(url) === false).map(([url]) => url);
    for (const url of gone) held.delete(url);
    revokePreviews(gone);
    if (held.size === 0) {
      waiting.delete(qc);
      stop();
    }
  });
}
