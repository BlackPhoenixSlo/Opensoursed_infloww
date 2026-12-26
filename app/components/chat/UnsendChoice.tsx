"use client";

import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";

import { useActionAllowed } from "@/components/shell/useGrantedPages";
import { ifAlert, ifConfirm } from "@/components/ui/ifConfirm";
import type { useUnsendMessage } from "@/hooks/useUnsendMessage";
import { errText } from "@/lib/errText";
import { enqueueIdleChunks } from "@/lib/idlePreload";
import { lazyModule, useLazyModule } from "@/lib/lazyModule";
import { shortPlatformName, useFallbackPlatform, type AccountPlatform } from "@/lib/platform";
import { platformRow } from "@/lib/platformTable";
import type { OFMessage } from "@/lib/relay";

const dialogMod = lazyModule(() => import("./UnsendChoiceDialog"));

export type UnsendScope = "chat" | "all";
type Unsender = Pick<ReturnType<typeof useUnsendMessage>, "unsendOne" | "unsendQueue">;

export function useUnsendChoice(unsender: Unsender, accountPlatform: AccountPlatform | null): { onUnsend: ((msg: OFMessage) => void) | undefined; dialog: ReactNode } {
  const fallback = useFallbackPlatform();
  const platform = accountPlatform ?? fallback;
  const site = shortPlatformName(platform);
  const dayLimit = platformRow(platform)?.unsendWithinDay ?? false;
  const allowed = useActionAllowed("unsend");
  const queueAllowed = useActionAllowed("mass-message");
  const promptedQueuesRef = useRef<Set<number>>(new Set());
  const [ask, setAsk] = useState<OFMessage | null>(null);
  const mod = useLazyModule(dialogMod, ask !== null);
  useEffect(() => (allowed ? enqueueIdleChunks([dialogMod], 3) : undefined), [allowed]);

  const run = useCallback(async (msg: OFMessage, scope: UnsendScope | null) => {
    let resp: Awaited<ReturnType<Unsender["unsendOne"]>> = null;
    try {
      resp = await unsender.unsendOne(msg);
    } catch (err) {
      const reason = errText(err);
      await ifAlert(`Couldn't unsend: ${reason}`);
      return;
    }
    if (scope === "chat" || !queueAllowed) return;
    const queue = resp?.queue;
    if (!queue?.id) {
      if (scope === "all") await ifAlert(`Unsent from this conversation only: ${site} returned no mass send to unsend for all recipients.`);
      return;
    }
    const open = !queue.isCanceled && queue.canUnsend !== false;
    if (scope === "all") {
      if (!open) {
        await ifAlert(`Unsent from this conversation only: ${site} no longer lets this mass send be unsent for all recipients.`);
        return;
      }
    } else {
      if (promptedQueuesRef.current.has(queue.id)) return;
      promptedQueuesRef.current.add(queue.id);
      if (!open) return;
      const total = queue.sentCount ?? 0;
      const viewed = queue.viewedCount ?? 0;
      const summary = total
        ? `Sent to ${total} fan${total === 1 ? "" : "s"}${viewed ? `, ${viewed} viewed` : ""}.`
        : "";
      if (!(await ifConfirm(`This message was part of a mass send. ${summary} Also unsend it for all recipients?`, { danger: true }))) return;
    }
    try {
      await unsender.unsendQueue(queue.id);
    } catch (err) {
      const reason = errText(err);
      await ifAlert(`Mass-unsend failed: ${reason}`);
    }
  }, [unsender, queueAllowed, site]);

  const onUnsend = useCallback(async (msg: OFMessage) => {
    const id = Number(msg.id);
    if (!Number.isFinite(id) || id <= 0) return;
    if (queueAllowed && msg.isFromQueue && msg.canUnsendQueue !== false) {
      setAsk(msg);
      return;
    }
    if (!(await ifConfirm(`Unsend this message from this chat?${dayLimit ? ` ${site} allows this within ~24h.` : ""}`, { danger: true }))) return;
    void run(msg, null);
  }, [run, queueAllowed, dayLimit]);

  const cancel = useCallback(() => setAsk(null), []);
  const dialog = ask && mod && (
    <mod.UnsendChoiceDialog
      dayLimit={dayLimit}
      site={site}
      onChoose={(scope) => {
        setAsk(null);
        void run(ask, scope);
      }}
      onCancel={cancel}
    />
  );
  return { onUnsend: allowed ? onUnsend : undefined, dialog };
}
