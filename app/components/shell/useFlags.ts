"use client";

import { useAppliedSettings, type FeatureFlag, type FeatureFlags } from "@/lib/appliedSettings";
import { MANAGER_FLAGS, MIRROR_PLATFORMS, NO_FLAGS, managerFlag } from "@/lib/featureFlags";

function absentMirrorFlags(): FeatureFlag[] {
  const present = process.env.NEXT_PUBLIC_MIRRORS_PRESENT;
  if (present === undefined) return [];
  const built = new Set(present.split(","));
  return MIRROR_PLATFORMS.filter((p) => !built.has(p)).map(managerFlag);
}

function resolveFlags(q: ReturnType<typeof useAppliedSettings>): FeatureFlags {
  const stored = q.data?.flags;
  const unset = stored ? MANAGER_FLAGS.filter((f) => stored[f] === undefined) : [];
  const flags: FeatureFlags = !stored ? NO_FLAGS
    : unset.length ? { ...stored, ...Object.fromEntries(unset.map((f) => [f, true])) } as FeatureFlags : stored as FeatureFlags;
  const absent = absentMirrorFlags();
  const off = MIRROR_PLATFORMS.map(managerFlag).filter((f) => flags[f] && (q.isError || absent.includes(f)));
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
