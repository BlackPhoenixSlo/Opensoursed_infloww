"use client";


import { useEffect, type RefObject } from "react";
import { useQuery } from "@tanstack/react-query";
import { useScope } from "@/contexts/ScopeContext";
import { mirrorPageOfPath } from "@/lib/of-mirror-route";
import { bindMirrorFrame } from "@/lib/ofMirrorDom";
import { ofMeQuery } from "@/lib/ofMirrorIdentity";
import { bindFeedSearch, feedSearchHandlers } from "@/lib/ofMirrorPost";

export const PAGE = "streaming/dashboard/create";

export function useOfScheduleSearch(frameRef: RefObject<HTMLIFrameElement | null>, src: string): void {
  const { accountId } = useScope();
  const on = mirrorPageOfPath(src) === PAGE;
  const meId = useQuery(ofMeQuery(on ? accountId : null)).data?.id ?? undefined;
  useEffect(() => {
    const frame = frameRef.current;
    if (!frame || !on) return;
    const handlers = accountId ? feedSearchHandlers(accountId) : null;
    return bindMirrorFrame(frame, (doc) => bindFeedSearch(doc, { handlers, meId }));
  }, [frameRef, on, accountId, meId]);
}
