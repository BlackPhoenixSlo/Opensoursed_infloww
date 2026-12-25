import { afterEach, describe, expect, it, vi } from "vitest";

import type { AppliedSettings } from "@/lib/appliedSettings";
import { NO_FLAGS } from "@/lib/featureFlags";

const q = vi.hoisted(() => ({ value: { isPending: false, data: undefined } as { isPending: boolean; isPlaceholderData?: boolean; isError?: boolean; data?: Partial<AppliedSettings> } }));
vi.mock("@/lib/appliedSettings", () => ({ useAppliedSettings: () => q.value }));

import { useFlags } from "./useFlags";

afterEach(() => vi.unstubAllEnvs());

const ON = { fansly_manager: true, fanvue_manager: true, leak_tracker: true, privacy_manager: true };
const OFF = NO_FLAGS;

describe("useFlags", () => {
  it.each([
    ["pending", { isPending: true }, undefined, undefined],
    ["no data", { isPending: false }, undefined, OFF],
    ["previous scope", { isPending: false, isPlaceholderData: true, data: { flags: ON } }, undefined, undefined],
    ["failed refetch", { isPending: false, isError: true, data: { flags: ON } }, undefined, { ...OFF, fanvue_manager: true, leak_tracker: true, privacy_manager: false }],
    ["stored off", { isPending: false, data: { flags: OFF } }, undefined, OFF],
    ["fanvue_manager unset reads on", { isPending: false, data: { flags: { fansly_manager: false, leak_tracker: false, privacy_manager: false } } }, undefined, { ...OFF, fanvue_manager: true }],
    ["no mirror in the build", { isPending: false }, "1", OFF],
    ["no mirror keeps other flags", { isPending: false, data: { flags: ON } }, "1", { ...ON, fansly_manager: false }],
    ["mirror present", { isPending: false, data: { flags: { ...OFF, fansly_manager: true } } }, "", { ...OFF, fansly_manager: true }],
  ])("%s", (_, value, absent, want) => {
    q.value = value;
    if (absent !== undefined) vi.stubEnv("NEXT_PUBLIC_MIRRORS_PRESENT", absent ? "privacy" : "fansly,privacy");
    expect(useFlags()).toEqual(want);
  });

  it.each([
    ["privacy tree absent: off, others kept", ON, "1", "", { ...ON, privacy_manager: false }],
    ["privacy tree present: on", ON, "", "", ON],
    ["privacy tree present, stored off: off", { ...ON, privacy_manager: false }, "", "", { ...ON, privacy_manager: false }],
    ["both trees absent: both off", ON, "1", "1", { ...ON, privacy_manager: false, fansly_manager: false }],
  ])("%s", (_, flags, privacyAbsent, fanslyAbsent, want) => {
    q.value = { isPending: false, data: { flags } };
    vi.stubEnv("NEXT_PUBLIC_MIRRORS_PRESENT", [fanslyAbsent ? "" : "fansly", privacyAbsent ? "" : "privacy"].filter(Boolean).join(","));
    expect(useFlags()).toEqual(want);
  });

  it("hands back the stored flags object itself when no mirror is absent", () => {
    const flags = { ...ON };
    q.value = { isPending: false, data: { flags } };
    vi.stubEnv("NEXT_PUBLIC_MIRRORS_PRESENT", "fansly,privacy");
    expect(useFlags()).toBe(flags);
  });
});

it("a manager flag an older relay leaves out reads on", () => {
  q.value = { isPending: false, data: { flags: { fanvue_manager: false, leak_tracker: false } } };
  expect(useFlags()).toEqual({ ...OFF, fansly_manager: true, privacy_manager: true });
});

describe("fanvue_manager reads on unless stored false", () => {
  const older = { fansly_manager: true, leak_tracker: false, privacy_manager: false };
  it.each([
    ["no data stays off, as for fansly_manager", { isPending: false }, false],
    ["applied settings failed", { isPending: false, isError: true }, false],
    ["failed refetch keeps the stored value", { isPending: false, isError: true, data: { flags: { fansly_manager: true, fanvue_manager: true, leak_tracker: false, privacy_manager: false } } }, true],
    ["older relay without the key", { isPending: false, data: { flags: older } }, true],
    ["stored on", { isPending: false, data: { flags: { fansly_manager: false, fanvue_manager: true, leak_tracker: false, privacy_manager: false } } }, true],
    ["stored off", { isPending: false, data: { flags: { fansly_manager: true, fanvue_manager: false, leak_tracker: false, privacy_manager: false } } }, false],
    ["stored off survives a failed refetch", { isPending: false, isError: true, data: { flags: { fansly_manager: true, fanvue_manager: false, leak_tracker: false, privacy_manager: false } } }, false],
  ])("%s", (_, value, want) => {
    q.value = value;
    expect(useFlags()?.fanvue_manager).toBe(want);
  });
});
