"use client";

/**
 * The free trial in the chrome: the top bar's "You're on a free trial / N days
 * left" next to the sidebar toggle (Infloww's header FreeTrialRender, hidden
 * once the trial ends), the "Your 7-day free trial has started." banner under
 * the top bar while the trial runs (Infloww's `free_trial_started` global
 * banner; its close is remembered per principal), and the expired-trial nag
 * shown once per app start.
 * The nag never blocks: closing it carries on as normal, and nothing
 * remembers the close, so the next page load shows it again. Settings ›
 * Preferences "Disable free trial popup" (Applied `hide_trial_popup`) turns it
 * off; it waits for this load's own read of it (or its failure), never the
 * saved snapshot's, so it never flashes and a pre-save answer never shows it.
 */

import { useSyncExternalStore } from "react";
import { useIsRestoring } from "@tanstack/react-query";
import { X } from "lucide-react";

import { useUser } from "@/contexts/UserContext";
import { useChatter } from "@/contexts/ChatterContext";
import { InfoCircleSolid } from "@/components/shell/inflowwIcons";
import { useRootAttr } from "@/hooks/useRootAttr";
import { trialDaysLeft } from "@/lib/freeTrial";
import { lazyModule } from "@/lib/lazyModule";
import { useNoClickModule } from "@/lib/noClickModule";
import { subscribeToStorage } from "@/lib/storageSync";

const expiredDialogMod = lazyModule(() => import("./FreeTrialExpiredDialog"));

/** Days left on the signed-in principal's trial (the User cookie wins, as
 *  everywhere), 0 once over, null while unknown. */
export function useTrialDaysLeft(): number | null {
  const { user } = useUser();
  const { chatter } = useChatter();
  return trialDaysLeft(user ? user.created_at : chatter?.created_at);
}

export function FreeTrialBadge() {
  const days = useTrialDaysLeft();
  if (!days) return null;
  return (
    <div className="hidden md:flex flex-col justify-center leading-tight shrink-0">
      <span className="text-xs font-medium text-nav-fg-active">You&rsquo;re on a free trial</span>
      <span className="text-sm font-medium text-nav-fg">
        {days} {days === 1 ? "day" : "days"} left
      </span>
    </div>
  );
}

const BANNER_CLOSED_EVENT = "trial-started-banner-closed";
const subscribeBannerClosed = subscribeToStorage(BANNER_CLOSED_EVENT);
const bannerClosedKey = (id: string) => `trial-started-banner-closed:${id}`;

/** "Your 7-day free trial has started.": 40px under the top bar while the
 *  trial runs, until closed. `data-root-trial` grows `--chrome-top` by its
 *  48px (globals.css). The server render has no storage, so it shows after
 *  hydration. */
export function FreeTrialBanner() {
  const days = useTrialDaysLeft();
  const { user } = useUser();
  const { chatter } = useChatter();
  const id = user ? user.user_id : chatter?.chatter_id;
  const closed = useSyncExternalStore(
    subscribeBannerClosed,
    () => !id || localStorage.getItem(bannerClosedKey(id)) === "1",
    () => true,
  );
  useRootAttr("data-root-trial", !!days && !closed);
  if (!days || closed) return null;
  const close = () => {
    if (!id) return;
    localStorage.setItem(bannerClosedKey(id), "1");
    window.dispatchEvent(new Event(BANNER_CLOSED_EVENT));
  };
  return (
    <div
      data-trial-banner
      role="status"
      className="mx-3 mb-2 h-10 px-3 rounded-lg bg-info/[14.5%] flex items-center gap-2 text-sm text-nav-fg-active"
    >
      <InfoCircleSolid aria-hidden className="w-4 h-4 shrink-0 text-info" />
      <span className="flex-1 min-w-0 truncate">Your 7-day free trial has started.</span>
      <button
        type="button"
        onClick={close}
        className="w-[26px] h-[26px] shrink-0 rounded-md bg-nav-surface hover:bg-nav-hover grid place-items-center text-nav-fg-active"
        aria-label="Close banner"
      >
        <X aria-hidden className="w-3 h-3" />
      </button>
    </div>
  );
}

export function FreeTrialExpiredModal() {
  const days = useTrialDaysLeft();
  const expired = days === 0;
  // The snapshot restore lands after mount and copies the saved fetch count, which
  // "fetched since mount" can't tell from this load's read: start reading once it's in.
  const restoring = useIsRestoring();
  const want = expired && !restoring;
  const mod = useNoClickModule(expiredDialogMod, "trial_expired", want, days != null && days <= 1);
  if (!want || !mod) return null;
  const ExpiredNag = mod.default;
  return <ExpiredNag />;
}
