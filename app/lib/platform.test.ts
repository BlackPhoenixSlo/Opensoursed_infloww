import { readFileSync, readdirSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";

import {
  CAPABILITIES, LIVE_CHECK_LIGHTS, METHOD_CAPABILITY, canMethod, scopeCan, PLATFORMS, PLATFORM_KEY, PLATFORM_NAME, accountCan, accountPlatform, aOrAn, can, canAccount, copyPlatformName, creatorIdIsUuid,
  getPlatform, liveCheck, platformRow, profileUrl, resetPlatformForTests, type AccountPlatform, type Capability, type LiveCheckMethod, type Platform,
} from "@/lib/platform";

const FANSLY_CAN: Capability[] = [
  "mass_history", "like_message", "gif_search", "follow", "ready_made_mass", "posts", "notifications", "mark_read",
  "fan_profile", "send", "reply_to_message_id", "media_files",
];
const FANVUE_CAN: Capability[] = [
  "chat_media", "subscriber_chart", "mark_unread", "filter_folders", "fan_activity", "notifications", "mark_read", "send", "media_files",
];

describe("can", () => {
  const rows: [Platform | null, Capability, boolean][] = [
    ...CAPABILITIES.map((c) => ["onlyfans", c, true] as [Platform, Capability, boolean]),
    ...CAPABILITIES.map((c) => ["fansly", c, FANSLY_CAN.includes(c)] as [Platform, Capability, boolean]),
    ...CAPABILITIES.map((c) => ["fanvue", c, FANVUE_CAN.includes(c)] as [Platform, Capability, boolean]),
    ...CAPABILITIES.map((c) => ["privacy", c, c === "send"] as [Platform, Capability, boolean]),
    ...CAPABILITIES.map((c) => ["loyalfans", c, c === "fan_profile" || c === "send"] as [Platform, Capability, boolean]),
    ...CAPABILITIES.map((c) => [null, c, false] as [null, Capability, boolean]),
  ];
  it.each(rows)("%s can %s → %s", (p, cap, want) => {
    expect(can(p, cap)).toBe(want);
  });

  it("lists the expected capability and refusal totals", () => {
    expect(CAPABILITIES).toHaveLength(38);
    expect(PLATFORMS.map((p) => [p.key, p.lacks.length])).toEqual([["onlyfans", 0], ["fansly", 26], ["fanvue", 29], ["privacy", 37], ["loyalfans", 36]]);
  });

  it("every row's Unproven capabilities are a subset of its lacks", () => {
    for (const p of PLATFORMS) {
      const lacks: readonly Capability[] = p.lacks;
      expect(p.unproven.filter((c) => !lacks.includes(c)), p.key).toEqual([]);
    }
  });

  it.each<[Platform, Capability[]]>([
    ["onlyfans", []],
    ["fansly", ["block", "chat_media", "mass_message", "scheduled_mass", "notifications_read", "fan_activity"]],
    ["fanvue", ["block", "vault_remove", "mass_message", "mass_history", "discount", "native_templates",
      "ready_made_mass", "posts", "stories", "fan_profile"]],
    ["privacy", [
      "pin_message", "mark_unread", "restrict", "block", "chat_search", "chat_media", "vault_remove", "mass_message",
      "scheduled_mass", "mass_history", "discount", "native_templates", "notifications_read", "subscriber_chart",
      "fan_activity", "native_welcome", "like_message", "delete_chat", "gif_search", "ready_made_mass", "posts", "stories",
      "notifications", "mark_read", "fan_profile",
    ]],
    ["loyalfans", [
      "pin_message", "mark_unread", "restrict", "block", "chat_search", "chat_media", "vault_remove", "mass_message",
      "scheduled_mass", "mass_history", "discount", "native_templates", "notifications_read", "subscriber_chart",
      "fan_activity", "native_welcome", "like_message", "delete_chat", "gif_search", "follow", "ready_made_mass",
      "posts", "stories", "notifications", "mark_read",
    ]],
  ])("%s Unproven capabilities", (key, want) => {
    expect([...platformRow(key).unproven]).toEqual(want);
  });
});

describe("the Fanvue row", () => {
  it("links by consent: no extension form, no session prompt, no login proxy, profile on fanvue.com", () => {
    expect(platformRow("fanvue")).toMatchObject({
      label: "Fanvue", relink: "fanvue", loginDefault: "consent", extensionFormId: "", sessionPrompt: "none", bindsProxy: false,
      profileHost: "fanvue.com",
    });
    expect(platformRow("fanvue").logo.length).toBeGreaterThan(0);
  });
});

describe("profileUrl", () => {
  it.each<[Platform, string, string]>([
    ["onlyfans", "fixturefan", "https://onlyfans.com/fixturefan"],
    ["fansly", "fixturefan", "https://fansly.com/fixturefan"],
    ["fanvue", "fixturefan", "https://fanvue.com/fixturefan"],
    ["fanvue", "a b/c", "https://fanvue.com/a%20b%2Fc"],
  ])("%s %s → %s", (key, username, want) => {
    expect(profileUrl(platformRow(key), username)).toBe(want);
  });

  it("OnlyFans keeps no profile host, so Add Creator shows no handle prefix for it", () => {
    expect(platformRow("onlyfans").profileHost).toBeNull();
  });
});

describe("accountCan", () => {
  const accounts = [{ id: "of", platform: "onlyfans" }, { id: "fa", platform: "fansly" }, { id: "legacy" }];
  it.each<[string, string, Capability, boolean]>([
    ["an OnlyFans Creator", "of", "notifications_read", true],
    ["a Fansly Creator", "fa", "notifications_read", false],
    ["a Fansly Creator's fan activity", "fa", "fan_activity", false],
    ["a Fansly Creator's native welcome", "fa", "native_welcome", false],
    ["an OnlyFans Creator's native welcome", "of", "native_welcome", true],
    ["a Creator with no stored platform reads as OnlyFans", "legacy", "fan_activity", true],
    ["a Creator not in the accounts list is refused", "gone", "fan_activity", false],
  ])("%s", (_n, id, cap, want) => {
    expect(accountCan(accounts, id, cap)).toBe(want);
  });
});

describe("Platform names and keys read from the table", () => {
  it("PLATFORM_NAME is each row's label, and the unregistered key is Unknown platform", () => {
    expect(PLATFORM_NAME).toEqual({
      onlyfans: "OnlyFans", fansly: "Fansly", fanvue: "Fanvue", privacy: "privacy.com.br", loyalfans: "LoyalFans", unknown: "Unknown platform",
    });
  });

  it.each<[string, { platform?: string | null }, AccountPlatform]>([
    ["missing", {}, "onlyfans"],
    ["null", { platform: null }, "onlyfans"],
    ["empty", { platform: "" }, "onlyfans"],
    ["blank", { platform: "  " }, "onlyfans"],
    ["unregistered", { platform: "mym" }, "unknown"],
    ["onlyfans", { platform: "onlyfans" }, "onlyfans"],
    ["fansly", { platform: "fansly" }, "fansly"],
    ["fansly, as the Relay normalises it", { platform: " Fansly " }, "fansly"],
    ["fanvue", { platform: "fanvue" }, "fanvue"],
  ])("accountPlatform: %s platform", (_, a, want) => {
    expect(accountPlatform(a)).toBe(want);
  });

  it("an unregistered key is Unknown platform: every Capability false, no row, not a table key", () => {
    const p = accountPlatform({ platform: "mym" });
    expect(PLATFORM_NAME[p]).toBe("Unknown platform");
    expect(CAPABILITIES.filter((c) => can(p, c))).toEqual([]);
    expect(platformRow(p)).toBeUndefined();
    expect(PLATFORMS.map((r) => r.key)).toEqual(["onlyfans", "fansly", "fanvue", "privacy", "loyalfans"]);
  });

  it("an account with an unregistered key is refused every Capability", () => {
    const accounts = [{ id: "x", platform: "mym" }];
    expect(CAPABILITIES.filter((c) => accountCan(accounts, "x", c))).toEqual([]);
  });

  it.each<[string | null, Platform]>([[null, "onlyfans"], ["fansly", "fansly"], ["mym", "onlyfans"], ["onlyfans", "onlyfans"]])(
    "stored switch %s reads %s",
    (raw, want) => {
      if (raw === null) window.localStorage.removeItem(PLATFORM_KEY);
      else window.localStorage.setItem(PLATFORM_KEY, raw);
      resetPlatformForTests();
      expect(getPlatform()).toBe(want);
      window.localStorage.removeItem(PLATFORM_KEY);
      resetPlatformForTests();
    },
  );
});

type BranchAllow = Record<string, { hits: number; reason: string }>;

const PLATFORM_BRANCH_ALLOW: BranchAllow = {
  "stats/ChatExport.tsx": { hits: 1, reason: "single-platform gate: chat export lists OnlyFans Creators only (owner D4)" },
  "fansly-manager/FanslyManagerPage.tsx": { hits: 1, reason: "mirror-owned single-platform gate" },
  "lib/fanvueManagerRoute.ts": { hits: 1, reason: "Manager-owned single-platform gate, like FanslyManagerPage" },
  "hooks/useSendMessage.ts": { hits: 1, reason: "only Fanvue's platform_lacks 501 proves nothing was sent; OF/Fansly 501 stays uncertain as on main" },
  "growth/PromotionTab.tsx": { hits: 1, reason: "promo `source` field (made on OnlyFans vs here), not a Creator's Platform" },
  "setup/privacyLogin.ts": { hits: 1, reason: "the pasted extension blob's own `platform` field, not a Creator's Platform" },
  "shell/idlePreloadPlan.ts": { hits: 2, reason: "single-platform gate: idle preloads skip OnlyFans-only pages elsewhere" },
  "chat/MessagesPro.tsx": { hits: 1, reason: "single-platform gate: the idle bought check reads OnlyFans' purchased chat media only" },
  "chat/ChatSurface.tsx": { hits: 1, reason: "single-platform gate: the Seen-pointer poll reads OnlyFans' chat lastReadMessageId only" },
};

function platformBranches(source: string, keys: readonly string[]): string[] {
  const k = `["'](?:${keys.join("|")})["']`;
  const branch = new RegExp(`[!=]==?\\s*${k}|${k}\\s*[!=]==?`);
  return source.split("\n").flatMap((line, i) => (branch.test(line) ? [`${i + 1}: ${line.trim()}`] : []));
}

function platformBranchOffenders(
  files: readonly { path: string; source: string }[], keys: readonly string[], allow: BranchAllow,
): string[] {
  return files.flatMap((f) => {
    const hits = platformBranches(f.source, keys);
    const want = allow[f.path]?.hits ?? 0;
    if (hits.length === want) return [];
    const lines = hits.map((l) => `${f.path}:${l}`);
    return want ? [`${f.path}: allowlisted ${want}, found ${hits.length}`, ...lines] : lines;
  });
}

describe("Platform-branch scan: components read the row, never a literal Platform key", () => {
  const KEYS = PLATFORMS.map((p) => p.key);
  const seeded = 'const fansly = account.platform === "fansly";';

  it.each<[string, string, string[]]>([
    ["=== a key", seeded, ['1: const fansly = account.platform === "fansly";']],
    ["== a key", 'if (p == "onlyfans") x();', ['1: if (p == "onlyfans") x();']],
    ["!== a key", "ok = p !== 'fansly';", ["1: ok = p !== 'fansly';"]],
    ["the key first", 'if ("fansly" === p) x();', ['1: if ("fansly" === p) x();']],
    ["a key outside a comparison", 'const at = "fansly";\nsetPlatform("onlyfans");', []],
    ["an unregistered key", 'p === "mym"', []],
  ])("flags %s", (_n, src, want) => {
    expect(platformBranches(src, KEYS)).toEqual(want);
  });

  it("fails on a seeded branch in a scratch component, passes it on the allowlist, and fails a second one there", () => {
    const files = [{ path: "setup/Scratch.tsx", source: `export const x = 1;\n${seeded}` }];
    const allow = { "setup/Scratch.tsx": { hits: 1, reason: "scratch" } };
    expect(platformBranchOffenders(files, KEYS, {})).toEqual(['setup/Scratch.tsx:2: const fansly = account.platform === "fansly";']);
    expect(platformBranchOffenders(files, KEYS, allow)).toEqual([]);
    const grown = [{ path: "setup/Scratch.tsx", source: `${files[0].source}\nif (p === "onlyfans") x();` }];
    expect(platformBranchOffenders(grown, KEYS, allow)).toEqual([
      "setup/Scratch.tsx: allowlisted 1, found 2",
      'setup/Scratch.tsx:2: const fansly = account.platform === "fansly";',
      'setup/Scratch.tsx:3: if (p === "onlyfans") x();',
    ]);
    expect(platformBranchOffenders([{ path: "setup/Scratch.tsx", source: "" }], KEYS, allow))
      .toEqual(["setup/Scratch.tsx: allowlisted 1, found 0"]);
  });

  it("components, hooks and lib stay within the literal platform branch allowlist", () => {
    const files = ["components", "hooks", "lib"].flatMap((root) => {
      const dir = resolve(__dirname, "..", root);
      return readdirSync(dir, { recursive: true, encoding: "utf8" })
        .filter((f) => /\.tsx?$/.test(f) && !/\.test\.tsx?$/.test(f) && !f.split("/").includes("node_modules"))
        .filter((f) => root !== "lib" || f !== "platform.ts")
        .map((f) => ({ path: root === "components" ? f : `${root}/${f}`, source: readFileSync(resolve(dir, f), "utf8") }));
    });
    expect(platformBranchOffenders(files, KEYS, PLATFORM_BRANCH_ALLOW)).toEqual([]);
    const paths = new Set(files.map((f) => f.path));
    expect(Object.keys(PLATFORM_BRANCH_ALLOW).filter((p) => !paths.has(p))).toEqual([]);
  });
});

describe("Live-check grants light a lacked Capability for the granted Creator only", () => {
  it("LIVE_CHECK_LIGHTS is the three-entry literal", () => {
    expect(LIVE_CHECK_LIGHTS).toEqual({
      send_mass_message: ["mass_message"], schedule_mass_message: ["mass_message", "scheduled_mass"],
      cancel_scheduled_mass_message: [],
    });
  });

  it.each<[string, { live_check?: string[] }, LiveCheckMethod, boolean]>([
    ["no field", {}, "send_mass_message", false],
    ["the granted method", { live_check: ["send_mass_message"] }, "send_mass_message", true],
    ["another method", { live_check: ["send_mass_message"] }, "schedule_mass_message", false],
    ["a cancel grant", { live_check: ["cancel_scheduled_mass_message"] }, "cancel_scheduled_mass_message", true],
  ])("liveCheck: %s", (_n, a, method, want) => {
    expect(liveCheck(a, method)).toBe(want);
  });

  it.each<[string, string[] | undefined, boolean]>([
    ["no grant", undefined, false],
    ["send grant", ["send_mass_message"], true],
    ["schedule grant", ["schedule_mass_message"], true],
    ["cancel-only grant", ["cancel_scheduled_mass_message"], false],
    ["a lane grant outside the map", ["priority_mass", "constructor", "__proto__"], false],
  ])("a Fansly Creator with %s → mass_message %s", (_n, live_check, want) => {
    expect(canAccount({ platform: "fansly", live_check }, "mass_message")).toBe(want);
  });

  it.each<[string, string[] | undefined, boolean]>([
    ["no grant", undefined, false],
    ["send grant", ["send_mass_message"], false],
    ["schedule grant", ["schedule_mass_message"], true],
    ["cancel-only grant", ["cancel_scheduled_mass_message"], false],
  ])("a Fansly Creator with %s → scheduled_mass %s", (_n, live_check, want) => {
    expect(canAccount({ platform: "fansly", live_check }, "scheduled_mass")).toBe(want);
  });

  it("a grant touches no other Capability", () => {
    const granted = { platform: "fansly", live_check: ["send_mass_message", "schedule_mass_message", "cancel_scheduled_mass_message"] satisfies LiveCheckMethod[] };
    expect(CAPABILITIES.filter((c) => canAccount(granted, c) && !FANSLY_CAN.includes(c))).toEqual(["mass_message", "scheduled_mass"]);
  });

  it("another Fansly Creator without the field stays dark", () => {
    const roster = [{ id: "nova", platform: "fansly", live_check: ["send_mass_message"] satisfies LiveCheckMethod[] }, { id: "dark", platform: "fansly" }];
    expect(roster.map((a) => canAccount(a, "mass_message"))).toEqual([true, false]);
  });

  it("OnlyFans is unchanged with or without a field", () => {
    const grants: (LiveCheckMethod[] | undefined)[] = [undefined, [], ["send_mass_message"]];
    for (const live_check of grants) {
      expect(CAPABILITIES.filter((c) => !canAccount({ platform: "onlyfans", live_check }, c))).toEqual([]);
    }
  });

  it("scheduled mass: OnlyFans has it, Fansly holds it for a Live check, Fanvue lacks it", () => {
    expect([can("onlyfans", "scheduled_mass"), can("fansly", "scheduled_mass"), can("fanvue", "scheduled_mass")]).toEqual([true, false, false]);
    expect(platformRow("fansly").unproven).toContain("scheduled_mass");
    expect(platformRow("fanvue").unproven).not.toContain("scheduled_mass");
  });

  it("can(platform, cap) is unchanged: Fansly still lacks mass_message", () => {
    expect(can("fansly", "mass_message")).toBe(false);
    expect(platformRow("fansly").lacks).toContain("mass_message");
  });
});

it.each([
  ["native", { platform: "onlyfans" }, true],
  ["granted", { platform: "fansly", live_check: ["schedule_mass_message"] }, true],
  ["ungranted", { platform: "fansly" }, false],
  ["missing", null, false],
] satisfies [string, Parameters<typeof canMethod>[0], boolean][])("canMethod covers a %s sender", (_label, row, expected) => {
  expect(canMethod(row, "schedule_mass_message")).toBe(expected);
});

it.each([
  ["send_mass_message", "mass_message"], ["schedule_mass_message", "scheduled_mass"], ["cancel_scheduled_mass_message", "scheduled_mass"],
] satisfies [LiveCheckMethod, Capability][])("%s reads the native %s Capability", (method, cap) => {
  expect(METHOD_CAPABILITY[method]).toBe(cap);
});

it("a Fanvue send grant does not reach scheduling or cancel", () => {
  const row = { platform: "fanvue", live_check: ["send_mass_message"] satisfies LiveCheckMethod[] };
  expect([canMethod(row, "send_mass_message"), canMethod(row, "schedule_mass_message"), canMethod(row, "cancel_scheduled_mass_message")])
    .toEqual([true, false, false]);
});

it.each([
  [[], true],
  [[{ platform: "fansly" }], false],
  [[{ platform: "fansly", live_check: ["send_mass_message"] }], true],
] satisfies [Parameters<typeof scopeCan>[0], boolean][])("scopeCan prefers roster %j", (roster, expected) => {
  expect(scopeCan(roster, ["onlyfans"], "mass_message")).toBe(expected);
});

describe("copyPlatformName", () => {
  it.each<[AccountPlatform | null | undefined, string]>([
    ["onlyfans", "OnlyFans"], ["fansly", "Fansly"], ["fanvue", "Fanvue"], ["privacy", "privacy.com.br"], ["loyalfans", "LoyalFans"], ["unknown", "OnlyFans"],
    [null, "OnlyFans"], [undefined, "OnlyFans"],
  ])("%s → %s", (p, want) => {
    expect(copyPlatformName(p)).toBe(want);
  });
});

describe("aOrAn", () => {
  it.each([["OnlyFans", "an OnlyFans"], ["Fansly", "a Fansly"], ["Fanvue", "a Fanvue"], ["privacy.com.br", "a privacy.com.br"]])("%s", (name, want) => {
    expect(aOrAn(name)).toBe(want);
  });
});

describe("creatorIdIsUuid", () => {
  it.each([
    ["fanvue", { platform: "fanvue" }, true], ["onlyfans", { platform: "onlyfans" }, false],
    ["fansly", { platform: "fansly" }, false], ["blank (OnlyFans)", { platform: "" }, false],
    ["unknown", { platform: "nope" }, false], ["no row", undefined, false],
  ])("%s", (_n, row, want) => {
    expect(creatorIdIsUuid(row)).toBe(want);
  });
});
