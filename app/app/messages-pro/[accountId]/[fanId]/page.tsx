"use client";


import { use, useMemo } from "react";

import * as chatSurfaceModule from "@/components/chat/ChatSurface";
import { primeChatSurface } from "@/components/chat/LazyChatSurface";
import { preloadFanList } from "@/components/chat/LazyFanList";
import { MessagesPro } from "@/components/chat/MessagesPro";
import { ModelGroupProvider } from "@/contexts/ModelGroupContext";
import { LG } from "@/hooks/useIsDesktop";
import { fanIdFromParam } from "@/lib/fanId";

primeChatSurface(chatSurfaceModule);
if (typeof window !== "undefined" && typeof window.matchMedia === "function" && window.matchMedia(LG).matches) {
  preloadFanList();
}

export default function DeepLinkPage({
  params,
}: { params: Promise<{ accountId: string; fanId: string }> }) {
  const { accountId, fanId: fanIdStr } = use(params);
  // Keep the id as the URL spelled it: Number() corrupts Fansly snowflakes (> 2^53) into a ghost fan.
  const fanId = useMemo(() => fanIdFromParam(fanIdStr), [fanIdStr]);
  const deepLink = useMemo(
    () => (fanId == null ? null : { accountId, fanId }),
    [accountId, fanId],
  );

  // Guard after every hook: an early return above a hook changes the hook count (React #310).
  if (deepLink == null) {
    return (
      <div className="grid place-items-center h-chat text-sm text-err">
        Invalid fan id: {fanIdStr}
      </div>
    );
  }

  return (
    <ModelGroupProvider>
      <MessagesPro key={`${accountId}:${fanIdStr}`} deepLink={deepLink} />
    </ModelGroupProvider>
  );
}
