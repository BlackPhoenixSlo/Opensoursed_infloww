"use client";


import { useEffect, useRef, useState } from "react";

import { useAccountAvatar, pickAvatarUrl, ownAvatar, fetchOwnProfile, type AccountAvatar } from "@/hooks/useAccountAvatar";
import { useDeferredMount } from "@/hooks/useDeferredMount";
import { type AccountMeta } from "@/lib/relay";

export type AvatarAccount = Pick<AccountMeta, "id" | "nickname" | "color"> & Partial<Pick<AccountMeta, "session_dead_at">>;
import { onAccountSessionCaptured } from "@/lib/accountSession";
import { proxyImage, thumbWidth } from "@/lib/mediaUrl";
import { cn } from "@/lib/utils";

type PictureProps = { account: AvatarAccount; letters: 0 | 1 | 2; initialClassName: string; sizePx?: number };
export type AvatarHealth = { profile?: AccountAvatar | null; settled: boolean };

export function AccountAvatarPicture({ health, deferMs = 0, ...props }: PictureProps & { health?: AvatarHealth; deferMs?: number }) {
  const verified = ownAvatar(health?.profile, props.account.id);
  const ready = useDeferredMount(deferMs > 0 ? 500 : 0, deferMs) && !props.account.session_dead_at;
  const q = useAccountAvatar(props.account.id, ready && (!health || (health.settled && !verified)));
  const rawUrl = pickAvatarUrl(verified ?? q.data);
  return <Picture key={JSON.stringify([props.account.id, rawUrl])} {...props} rawUrl={rawUrl} recoveryEnabled={ready && (!health || health.settled)} />;
}

function Picture({ account, letters, initialClassName, sizePx, rawUrl, recoveryEnabled }: PictureProps & {
  rawUrl: string | null; recoveryEnabled: boolean;
}) {
  const [recovered, setRecovered] = useState<string | null | undefined>();
  const [broken, setBroken] = useState(false);
  const recovery = useRef<AbortController | null>(null);
  // Ordinary health invalidation is not a new session or a new recovery budget.
  useEffect(() => {
    const unsubscribe = onAccountSessionCaptured(account.id, () => {
      // Abort synchronously, before a late transport completion can publish.
      recovery.current?.abort();
      recovery.current = null;
      setRecovered(undefined);
      setBroken(false);
    });
    return () => { unsubscribe(); recovery.current?.abort(); };
  }, [account.id]);
  const width = sizePx ? thumbWidth(sizePx) : 120;
  const url = proxyImage(recovered === undefined ? rawUrl : recovered, account.id, null, width, sizePx ? "cover" : undefined);
  const initial = (account.nickname || account.id || "?").trim().slice(0, letters).toUpperCase();

  useEffect(() => {
    if (!broken || !recoveryEnabled || recovery.current) return;
    const controller = new AbortController();
    recovery.current = controller;
    void fetchOwnProfile<AccountAvatar>(account.id, controller.signal).then((profile) => {
      if (controller.signal.aborted) return;
      const next = pickAvatarUrl(ownAvatar(profile, account.id));
      setRecovered(next);
      setBroken(!next || next === rawUrl);
    });
  }, [account.id, rawUrl, recoveryEnabled, broken]);

  return url && !broken ? (
    <img
      src={url}
      alt=""
      loading="lazy"
      decoding="async"
      fetchPriority="low"
      onError={() => setBroken(true)}
      className="w-full h-full object-cover"
    />
  ) : (
    <span
      className={cn("w-full h-full grid place-items-center text-white", initialClassName)}
      style={{ background: account.color || "#666" }}
    >
      {initial}
    </span>
  );
}
