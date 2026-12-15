"use client";

import { useAppliedSettings, type FeatureFlag, type FeatureFlags } from "@/lib/appliedSettings";
import { NO_FLAGS } from "@/lib/featureFlags";

const mirrorAbsent = (): Record<MirrorFlag, boolean> => ({
  fansly_manager: process.env.NEXT_PUBLIC_FANSLY_MIRROR_ABSENT === "1",
  privacy_manager: process.env.NEXT_PUBLIC_PRIVACY_MIRROR_ABSENT === "1",
});
const MIRROR_FLAGS = ["fansly_manager", "privacy_manager"] as const satisfies readonly FeatureFlag[];
type MirrorFlag = (typeof MIRROR_FLAGS)[number];

function resolveFlags(q: ReturnType<typeof useAppliedSettings>): FeatureFlags {
  const stored = q.data?.flags;
  const flags: FeatureFlags = !stored ? NO_FLAGS
    : stored.fanvue_manager === undefined ? { ...stored, fanvue_manager: true } : stored as FeatureFlags;
  const absent = mirrorAbsent();
  const off = MIRROR_FLAGS.filter((f) => flags[f] && (q.isError || absent[f]));
  if (off.length === 0) return flags;
  return { ...flags, ...Object.fromEntries(off.map((f) => [f, false])) };
}

export function useFlags(): FeatureFlags | undefined {
  const q = useAppliedSettings();
  if (q.isPending || q.isPlaceholderData || q.leakTrackerPending) return undefined;
  return resolveFlags(q);
}

export function useFlag(flag: FeatureFlag | undefined): boolean | undefined {
  const q = useAppliedSettings();
  if (!flag) return undefined;
  if (q.isPending || q.isPlaceholderData) return undefined;
  if (flag === "leak_tracker" && q.leakTrackerPending) return undefined;
  return resolveFlags(q)[flag];
}
