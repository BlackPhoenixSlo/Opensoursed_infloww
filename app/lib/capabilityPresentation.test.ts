import { describe, expect, it } from "vitest";

import {
  CAPABILITY_HIDDEN_UNRESOLVED, CAPS_PENDING_REASON, CAP_MODE, CAP_NOUN, UNKNOWN_PLATFORM_REASON, accountPresentation,
  capHold, capabilityPresentation, refusalOf, scopePresentation, type Presentation,
} from "@/lib/capabilityPresentation";
import {
  CAPABILITIES, PLATFORMS, accountPlatform, can, canAccount, type AccountPlatform, type Capability, type LiveCheckMethod,
} from "@/lib/platform";

const GREY: Capability[] = [
  "pin_message", "restrict", "block", "chat_search", "mass_message", "scheduled_mass", "discount", "native_welcome", "locked_text", "tagged_users",
  "like_message", "delete_chat", "gif_search", "follow", "ready_made_mass", "posts", "stories", "renewal_state", "media_files",
];

describe("CAP_MODE", () => {
  it("has exactly one mode per Capability", () => {
    expect(Object.keys(CAP_MODE).sort()).toEqual([...CAPABILITIES].sort());
    expect(Object.keys(CAP_NOUN).sort()).toEqual(CAPABILITIES.filter((c) => c !== "native_welcome").sort());
  });

  it("greys the action Capabilities and hides the rest", () => {
    expect(CAPABILITIES.filter((c) => CAP_MODE[c] === "grey")).toEqual(GREY);
  });

  it("holds no AI Capability, so no AI control's gate can read one", () => {
    expect(CAPABILITIES.filter((c) => c.split("_").includes("ai"))).toEqual([]);
  });
});

const lacks = (label: string, noun: string, mode: "grey" | "hide"): Presentation => ({ mode, kind: "lacks", reason: `${label} has no ${noun}` });
const FANVUE_SCHEDULED_MASS = "Fanvue picks a scheduled mass's recipients again at send time, after our audience check";
const unproven = (label: string, mode: "grey" | "hide"): Presentation => ({ mode, kind: "unproven", reason: `Not yet checked on ${label}` });

describe("capabilityPresentation", () => {
  it.each<[AccountPlatform, Capability, Presentation]>([
    ["onlyfans", "pin_message", { mode: "show" }],
    ["onlyfans", "tagged_users", { mode: "show" }],
    ["fansly", "pin_message", lacks("Fansly", "message pinning", "grey")],
    ["fansly", "chat_search", lacks("Fansly", "in-thread message search", "grey")],
    ["fansly", "discount", lacks("Fansly", "per-fan subscription discount", "grey")],
    ["fansly", "locked_text", lacks("Fansly", "locked text", "grey")],
    ["fansly", "follow", { mode: "show" }],
    ["onlyfans", "follow", { mode: "show" }],
    ["fanvue", "follow", lacks("Fanvue", "follow", "grey")],
    ["fansly", "tagged_users", lacks("Fansly", "tagged users", "grey")],
    ["fansly", "block", { mode: "grey", kind: "unproven", reason: "Fansly can block but not unblock from this app yet" }],
    ["fansly", "mass_message", unproven("Fansly", "grey")],
    ["fansly", "chat_media", unproven("Fansly", "hide")],
    ["fansly", "fan_activity", unproven("Fansly", "hide")],
    ["fansly", "filter_tips", lacks("Fansly", "tips filter", "hide")],
    ["fansly", "mass_history", { mode: "show" }],
    ["fanvue", "pin_message", lacks("Fanvue", "message pinning", "grey")],
    ["fanvue", "restrict", lacks("Fanvue", "restrict", "grey")],
    ["fanvue", "mass_message", unproven("Fanvue", "grey")],
    ["fanvue", "scheduled_mass", { mode: "grey", kind: "lacks", reason: FANVUE_SCHEDULED_MASS }],
    ["fansly", "scheduled_mass", unproven("Fansly", "grey")],
    ["onlyfans", "scheduled_mass", { mode: "show" }],
    ["fanvue", "native_welcome", { mode: "grey", kind: "lacks", reason: "This app can't read Fanvue's welcome settings" }],
    ["fansly", "native_welcome", { mode: "grey", kind: "lacks", reason: "This app can't read Fansly's welcome settings" }],
    ["fanvue", "locked_text", lacks("Fanvue", "locked text", "grey")],
    ["fanvue", "block", unproven("Fanvue", "grey")],
    ["fanvue", "discount", unproven("Fanvue", "grey")],
    ["fanvue", "fan_activity", { mode: "show" }],
    ["fanvue", "rich_text", lacks("Fanvue", "rich text", "hide")],
    ["fanvue", "chat_media", { mode: "show" }],
    ["fanvue", "like_message", lacks("Fanvue", "message likes", "grey")],
    ["fansly", "like_message", { mode: "show" }],
    ["onlyfans", "like_message", { mode: "show" }],
    ["fanvue", "delete_chat", lacks("Fanvue", "chat delete", "grey")],
    ["fansly", "delete_chat", lacks("Fansly", "chat delete", "grey")],
    ["onlyfans", "delete_chat", { mode: "show" }],
    ["fanvue", "gif_search", lacks("Fanvue", "GIF search", "grey")],
    ["fansly", "gif_search", { mode: "show" }],
    ["fanvue", "posts", unproven("Fanvue", "grey")],
    ["fanvue", "stories", unproven("Fanvue", "grey")],
    ["fansly", "posts", { mode: "show" }],
    ["fansly", "stories", lacks("Fansly", "stories", "grey")],
    ["onlyfans", "stories", { mode: "show" }],
    ["unknown", "pin_message", { mode: "grey", kind: "unknown", reason: UNKNOWN_PLATFORM_REASON }],
    ["unknown", "chat_media", { mode: "hide", kind: "unknown", reason: UNKNOWN_PLATFORM_REASON }],
  ])("%s %s", (p, cap, want) => {
    expect(capabilityPresentation(p, cap)).toEqual(want);
  });

  it("OnlyFans shows every Capability", () => {
    expect(CAPABILITIES.filter((c) => capabilityPresentation("onlyfans", c).mode !== "show")).toEqual([]);
  });

  it("answers show exactly when can is true, else the Capability's mode", () => {
    for (const p of [...PLATFORMS.map((r) => r.key), "unknown"] as AccountPlatform[]) {
      for (const c of CAPABILITIES) {
        const got = capabilityPresentation(p, c);
        expect(got.mode, `${p} ${c}`).toBe(can(p, c) ? "show" : CAP_MODE[c]);
      }
    }
  });

  it("kind is unproven exactly for the row's unproven list", () => {
    for (const row of PLATFORMS) {
      const got = CAPABILITIES.filter((c) => { const r = capabilityPresentation(row.key, c); return r.mode !== "show" && r.kind === "unproven"; });
      const listed: readonly Capability[] = row.unproven;
      expect(got, row.key).toEqual(CAPABILITIES.filter((c) => listed.includes(c)));
    }
  });
});

describe("accountPresentation honours a Live-check grant", () => {
  const owner = { platform: "fanvue", live_check: ["send_mass_message"] satisfies LiveCheckMethod[] };

  it("lights Fanvue mass_message and leaves every other Capability untouched", () => {
    expect(accountPresentation(owner, "mass_message")).toEqual({ mode: "show" });
    for (const c of CAPABILITIES.filter((x) => x !== "mass_message")) {
      expect(accountPresentation(owner, c), c).toEqual(capabilityPresentation("fanvue", c));
    }
  });

  it.each<[string, { platform?: string; live_check?: string[] }, Capability, Presentation]>([
    ["an ungranted Fanvue row", { platform: "fanvue" }, "mass_message", unproven("Fanvue", "grey")],
    ["a cancel-only grant", { platform: "fanvue", live_check: ["cancel_scheduled_mass_message"] }, "mass_message", unproven("Fanvue", "grey")],
    ["a Fansly schedule grant", { platform: "fansly", live_check: ["schedule_mass_message"] }, "mass_message", { mode: "show" }],
    ["a Fansly schedule grant on scheduled mass", { platform: "fansly", live_check: ["schedule_mass_message"] }, "scheduled_mass", { mode: "show" }],
    ["a Fansly send grant on scheduled mass", { platform: "fansly", live_check: ["send_mass_message"] }, "scheduled_mass", unproven("Fansly", "grey")],
    ["a Fanvue send grant on scheduled mass", { platform: "fanvue", live_check: ["send_mass_message"] }, "scheduled_mass", { mode: "grey", kind: "lacks", reason: FANVUE_SCHEDULED_MASS }],
    ["a grant on block", { platform: "fanvue", live_check: ["block_user"] }, "block", unproven("Fanvue", "grey")],
    ["a legacy row reads as OnlyFans", {}, "pin_message", { mode: "show" }],
    ["an unregistered platform", { platform: "mym" }, "block", { mode: "grey", kind: "unknown", reason: UNKNOWN_PLATFORM_REASON }],
  ])("%s", (_n, a, cap, want) => {
    expect(accountPresentation(a, cap)).toEqual(want);
  });

  it("answers show exactly when canAccount is true", () => {
    const rows = [owner, { platform: "fansly", live_check: ["schedule_mass_message"] }, { platform: "fanvue" }, { platform: "mym" }, {}];
    for (const a of rows) {
      for (const c of CAPABILITIES) {
        expect(accountPresentation(a, c).mode, `${accountPlatform(a)} ${c}`).toBe(canAccount(a, c) ? "show" : CAP_MODE[c]);
      }
    }
  });
});

describe("scopePresentation", () => {
  it.each<[string, { platform?: string; live_check?: string[] }[], [AccountPlatform, ...AccountPlatform[]], Capability, Presentation]>([
    ["OnlyFans + Fanvue shows when one can", [{ platform: "onlyfans" }, { platform: "fanvue" }], ["fanvue"], "pin_message", { mode: "show" }],
    ["Fansly + Fanvue with none able joins each Platform's reason", [{ platform: "fansly" }, { platform: "fanvue" }], ["onlyfans"],
      "pin_message", { mode: "grey", kind: "lacks", reason: "Fansly has no message pinning; Fanvue has no message pinning" }],
    ["one Platform twice reads once", [{ platform: "fanvue" }, { platform: "fanvue" }], ["onlyfans"], "block", unproven("Fanvue", "grey")],
    ["mixed kinds answer unproven", [{ platform: "fansly" }, { platform: "fanvue" }], ["onlyfans"],
      "discount", { mode: "grey", kind: "unproven", reason: "Fansly has no per-fan subscription discount; Not yet checked on Fanvue" }],
    ["a hide Capability hides", [{ platform: "fansly" }, { platform: "fanvue" }], ["onlyfans"],
      "rich_text", { mode: "hide", kind: "lacks", reason: "Fansly has no rich text; Fanvue has no rich text" }],
    ["a granted account lights the scope", [{ platform: "fansly" }, { platform: "fanvue", live_check: ["send_mass_message"] }], ["onlyfans"],
      "mass_message", { mode: "show" }],
    ["empty roster answers from an OnlyFans fallback", [], ["onlyfans"], "pin_message", { mode: "show" }],
    ["empty roster answers from a Fanvue fallback", [], ["fanvue"], "pin_message", lacks("Fanvue", "message pinning", "grey")],
    ["an unregistered account in the roster answers unknown", [{ platform: "mym" }], ["onlyfans"],
      "pin_message", { mode: "grey", kind: "unknown", reason: UNKNOWN_PLATFORM_REASON }],
  ])("%s", (_n, accounts, fallback, cap, want) => {
    expect(scopePresentation(accounts, fallback, cap)).toEqual(want);
  });
});

describe("refusalOf", () => {
  it.each<[string, Presentation, string | null]>([
    ["shown", { mode: "show" }, null],
    ["greyed", capabilityPresentation("fanvue", "posts"), "Not yet checked on Fanvue"],
    ["hidden", capabilityPresentation("fansly", "chat_media"), "Not yet checked on Fansly"],
    ["roster still loading", CAPABILITY_HIDDEN_UNRESOLVED, CAPS_PENDING_REASON],
    ["unrecognised platform", accountPresentation({ platform: "myspace" as AccountPlatform }, "posts"), UNKNOWN_PLATFORM_REASON],
  ])("%s", (_n, p, want) => {
    expect(refusalOf(p)).toBe(want);
  });
});

describe("capHold", () => {
  it.each<[string, Presentation, Capability, ReturnType<typeof capHold>]>([
    ["shown", { mode: "show" }, "follow", null],
    ["lacks", capabilityPresentation("fanvue", "follow"), "follow", { reason: "Fanvue has no follow", code: "platform_lacks:follow" }],
    ["unproven", capabilityPresentation("fanvue", "ready_made_mass"), "ready_made_mass",
      { reason: "Not yet checked on Fanvue", code: "not_built:ready_made_mass" }],
    ["roster still loading", CAPABILITY_HIDDEN_UNRESOLVED, "follow", { reason: CAPS_PENDING_REASON, code: "caps_pending:follow" }],
    ["unrecognised platform", accountPresentation({ platform: "myspace" as AccountPlatform }, "follow"), "follow",
      { reason: UNKNOWN_PLATFORM_REASON, code: "platform_unknown:follow" }],
  ])("%s", (_n, p, cap, want) => {
    expect(capHold(p, cap)).toEqual(want);
  });
});
