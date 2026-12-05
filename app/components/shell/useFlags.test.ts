import { afterEach, describe, expect, it, vi } from "vitest";

import type { AppliedSettings } from "@/lib/appliedSettings";
import { NO_FLAGS } from "@/lib/featureFlags";

const q = vi.hoisted(() => ({ value: { isPending: false, data: undefined } as { isPending: boolean; isPlaceholderData?: boolean; isError?: boolean; data?: Partial<AppliedSettings> } }));
vi.mock("@/lib/appliedSettings", () => ({ useAppliedSettings: () => q.value }));

import { useFlags } from "./useFlags";

afterEach(() => vi.unstubAllEnvs());

const ON = { fansly_manager: true, leak_tracker: true, privacy_manager: true };
const OFF = NO_FLAGS;

describe("useFlags", () => {
  it.each([
    ["pending", { isPending: true }, undefined, undefined],
    ["no data", { isPending: false }, undefined, OFF],
    ["previous scope", { isPending: false, isPlaceholderData: true, data: { flags: ON } }, undefined, undefined],
    ["failed refetch", { isPending: false, isError: true, data: { flags: ON } }, undefined, { ...OFF, leak_tracker: true }],
    ["stored off", { isPending: false, data: { flags: OFF } }, undefined, OFF],
    ["no mirror in the build", { isPending: false }, "1", OFF],
    ["no mirror keeps other flags", { isPending: false, data: { flags: ON } }, "1", { ...ON, fansly_manager: false }],
    ["mirror present", { isPending: false, data: { flags: { ...OFF, fansly_manager: true } } }, "", { ...OFF, fansly_manager: true }],
  ])("%s", (_, value, absent, want) => {
    q.value = value;
    if (absent !== undefined) vi.stubEnv("NEXT_PUBLIC_FANSLY_MIRROR_ABSENT", absent);
    expect(useFlags()).toEqual(want);
  });

  it.each([
    ["privacy tree absent: off, others kept", ON, "1", "", { ...ON, privacy_manager: false }],
    ["privacy tree present: on", ON, "", "", ON],
    ["privacy tree present, stored off: off", { ...ON, privacy_manager: false }, "", "", { ...ON, privacy_manager: false }],
    ["both trees absent: both off", ON, "1", "1", { ...ON, privacy_manager: false, fansly_manager: false }],
  ])("%s", (_, flags, privacyAbsent, fanslyAbsent, want) => {
    q.value = { isPending: false, data: { flags } };
    vi.stubEnv("NEXT_PUBLIC_PRIVACY_MIRROR_ABSENT", privacyAbsent);
    vi.stubEnv("NEXT_PUBLIC_FANSLY_MIRROR_ABSENT", fanslyAbsent);
    expect(useFlags()).toEqual(want);
  });

  it("hands back the stored flags object itself when no mirror is absent", () => {
    const flags = { ...ON };
    q.value = { isPending: false, data: { flags } };
    vi.stubEnv("NEXT_PUBLIC_PRIVACY_MIRROR_ABSENT", "");
    vi.stubEnv("NEXT_PUBLIC_FANSLY_MIRROR_ABSENT", "");
    expect(useFlags()).toBe(flags);
  });
});
