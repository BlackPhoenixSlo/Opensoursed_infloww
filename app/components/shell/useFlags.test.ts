import { afterEach, describe, expect, it, vi } from "vitest";

import type { AppliedSettings } from "@/lib/appliedSettings";
import { MANAGER_FLAGS, NO_FLAGS } from "@/lib/featureFlags";

const q = vi.hoisted(() => ({ value: { isPending: false, data: undefined } as { isPending: boolean; isPlaceholderData?: boolean; isError?: boolean; data?: Partial<AppliedSettings> } }));
vi.mock("@/lib/appliedSettings", () => ({ useAppliedSettings: () => q.value }));

import { useFlags } from "./useFlags";
import { withFlags } from "@/test-support/flags";

afterEach(() => vi.unstubAllEnvs());

const ON = withFlags({ fansly_manager: true, fanvue_manager: true, leak_tracker: true, privacy_manager: true });
const OFF = NO_FLAGS;
const UNSET_ON = { ...OFF, ...Object.fromEntries(MANAGER_FLAGS.map((f) => [f, true])) };

describe("useFlags", () => {
  it.each([
    ["pending", { isPending: true }, undefined, undefined],
    ["no data", { isPending: false }, undefined, OFF],
    ["previous scope", { isPending: false, isPlaceholderData: true, data: { flags: ON } }, undefined, undefined],
    ["failed refetch", { isPending: false, isError: true, data: { flags: ON } }, undefined, { ...OFF, fanvue_manager: true, leak_tracker: true, loyalfans_manager: false, privacy_manager: false }],
    ["stored off", { isPending: false, data: { flags: OFF } }, undefined, OFF],
    ["fanvue_manager unset reads on", { isPending: false, data: { flags: { fansly_manager: false, leak_tracker: false, privacy_manager: false } } }, undefined, { ...UNSET_ON, fansly_manager: false, privacy_manager: false }],
    ["no mirror in the build", { isPending: false }, "1", OFF],
    ["no mirror keeps other flags", { isPending: false, data: { flags: ON } }, "1", { ...ON, fansly_manager: false }],
    ["mirror present", { isPending: false, data: { flags: { ...OFF, fansly_manager: true } } }, "", { ...OFF, fansly_manager: true }],
  ])("%s", (_, value, absent, want) => {
    q.value = value;
    if (absent !== undefined) vi.stubEnv("NEXT_PUBLIC_MIRRORS_PRESENT", absent ? "loyalfans,privacy" : "fansly,loyalfans,privacy");
    expect(useFlags()).toEqual(want);
  });

  it.each([
    ["privacy tree absent: off, others kept", ON, "1", "", { ...ON, privacy_manager: false }],
    ["privacy tree present: on", ON, "", "", ON],
    ["privacy tree present, stored off: off", { ...ON, privacy_manager: false }, "", "", { ...ON, privacy_manager: false }],
    ["both trees absent: both off", ON, "1", "1", { ...ON, privacy_manager: false, fansly_manager: false }],
  ])("%s", (_, flags, privacyAbsent, fanslyAbsent, want) => {
    q.value = { isPending: false, data: { flags } };
    vi.stubEnv("NEXT_PUBLIC_MIRRORS_PRESENT", ["loyalfans", fanslyAbsent ? "" : "fansly", privacyAbsent ? "" : "privacy"].filter(Boolean).join(","));
    expect(useFlags()).toEqual(want);
  });

  it.each([
    ["LoyalFans tree absent: off, others kept", ON, "1", { ...ON, loyalfans_manager: false }],
    ["LoyalFans tree present: on", ON, "", ON],
    ["LoyalFans tree present, stored off: off", { ...ON, loyalfans_manager: false }, "", { ...ON, loyalfans_manager: false }],
  ])("%s", (_, flags, absent, want) => {
    q.value = { isPending: false, data: { flags } };
    vi.stubEnv("NEXT_PUBLIC_MIRRORS_PRESENT", absent ? "fansly,privacy" : "fansly,loyalfans,privacy");
    expect(useFlags()).toEqual(want);
  });

  it("hands back the stored flags object itself when no mirror is absent", () => {
    const flags = { ...ON };
    q.value = { isPending: false, data: { flags } };
    vi.stubEnv("NEXT_PUBLIC_MIRRORS_PRESENT", "fansly,loyalfans,privacy");
    expect(useFlags()).toBe(flags);
  });
});

it("a manager flag an older relay leaves out reads on", () => {
  q.value = { isPending: false, data: { flags: { fanvue_manager: false, leak_tracker: false } } };
  expect(useFlags()).toEqual({ ...UNSET_ON, fanvue_manager: false });
});

describe("fanvue_manager reads on unless stored false", () => {
  const older = { fansly_manager: true, leak_tracker: false, loyalfans_manager: false, privacy_manager: false };
  it.each([
    ["no data stays off, as for fansly_manager", { isPending: false }, false],
    ["applied settings failed", { isPending: false, isError: true }, false],
    ["failed refetch keeps the stored value", { isPending: false, isError: true, data: { flags: withFlags({ fansly_manager: true, fanvue_manager: true }) } }, true],
    ["older relay without the key", { isPending: false, data: { flags: older } }, true],
    ["stored on", { isPending: false, data: { flags: withFlags({ fanvue_manager: true }) } }, true],
    ["stored off", { isPending: false, data: { flags: withFlags({ fansly_manager: true }) } }, false],
    ["stored off survives a failed refetch", { isPending: false, isError: true, data: { flags: withFlags({ fansly_manager: true }) } }, false],
  ])("%s", (_, value, want) => {
    q.value = value;
    expect(useFlags()?.fanvue_manager).toBe(want);
  });
});
