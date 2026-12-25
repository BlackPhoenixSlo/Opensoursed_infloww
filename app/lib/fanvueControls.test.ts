import { describe, expect, it } from "vitest";

import { renderHook } from "@testing-library/react";
import { readFileSync } from "node:fs";
import { join } from "node:path";

import {
  AREA_LACKS, CAPTURE_LACKS, FANVUE_CONTROLS, FEATURE_LACKS, controlStatus, controlText, fanvueControl, fanvuePresentation, greyOf, refusalText, type ControlId,
  type ControlRow, type ControlStatus, type FanvueCap, type Presentation,
} from "@/lib/fanvueControls";
import { MANAGER_AI_ROUTES, type AiRouteKey } from "@/lib/fanvueAiRoutes";
import { fixtureFanvueReads } from "@/lib/fanvueFixtures";
import { readFailure, type ReadName } from "@/lib/fanvueReads";
import * as platform from "@/lib/platform";
import { useManagerControl } from "@/lib/useManagerControl";

const fake = (cap: FanvueCap): Presentation =>
  cap === "drops" ? { mode: "hide", reason: "fake hide" }
    : cap === "my_ai" ? { mode: "grey", reason: "platform_lacks:my_ai" }
      : { mode: "show" };

const row = (r: Omit<ControlRow, "id" | "page" | "label">): ControlRow => ({ id: "/vault#x", page: "/vault", label: "x", ...r });

describe("controlStatus: five rules, first wins", () => {
  const CASES: [string, ControlRow, ControlStatus][] = [
    ["hide beats a greying cap and a write", row({ hide: "fan-side", cap: "my_ai", backs: "write" }), { status: "hidden", reason: "fan-side" }],
    ["presentation hide beats reads", row({ cap: "drops", backs: ["vaultMedia"] }), { status: "hidden", reason: "fake hide" }],
    ["presentation grey beats a write", row({ cap: "my_ai", backs: "write" }), { status: "greyed", kind: "lacks", reason: "platform_lacks:my_ai" }],
    ["shown cap falls through to write", row({ cap: "block", backs: "write" }), { status: "greyed", kind: "not_wired", reason: "read-only for now", park: "writes" }],
    ["write", row({ backs: "write" }), { status: "greyed", kind: "not_wired", reason: "read-only for now", park: "writes" }],
    ["unrouted names the missing route", row({ backs: { unrouted: "posts" } }), { status: "greyed", kind: "not_wired", reason: "no Relay route yet: posts", park: "relay" }],
    ["unrouted carries an extra why", row({ backs: { unrouted: "posts", why: "may double-send" } }), { status: "greyed", kind: "not_wired", reason: "no Relay route yet: posts", park: "relay", why: "may double-send" }],
    ["a Lack carries its row's why", row({ cap: "my_ai", backs: "none", why: "may reply" }), { status: "greyed", kind: "lacks", reason: "platform_lacks:my_ai", why: "may reply" }],
    ["presentation grey on a none-backed Lack", row({ cap: "my_ai", backs: "none" }), { status: "greyed", kind: "lacks", reason: "platform_lacks:my_ai" }],
    ["shown cap with reads", row({ cap: "block", backs: ["chats"] }), { status: "wired" }],
    ["reads", row({ backs: ["vaultLists", "vaultMedia"] }), { status: "wired" }],
    ["none", row({ backs: "none" }), { status: "wired" }],
  ];
  it.each(CASES)("%s", (_name, r, want) => {
    expect(controlStatus(r, fake)).toEqual(want);
  });
});

const READS: Record<ReadName, true> = {
  me: true, chats: true, chat: true, folders: true, messages: true, chatMedia: true, vaultLists: true, vaultMedia: true, lists: true, listUsers: true,
  schedules: true, massMessages: true, notifications: true, notificationCount: true, revenue: true, payoutStats: true,
  earningsChart: true, topSpenders: true, subscribersChart: true, trackingLinks: true, fanRetention: true, spending: true,
  ingestHealth: true,
};

function backingProblem(r: ControlRow): string | null {
  if (controlStatus(r).status !== "wired") return null;
  if (r.backs === "none") return r.page === "nav" || r.page === "shell" ? null : "none off the nav";
  if (Array.isArray(r.backs)) {
    if (r.backs.length === 0) return "no reads";
    return r.backs.every((n) => n in READS) ? null : "unknown read";
  }
  if (typeof r.backs === "object" && "ai" in r.backs) {
    if (r.backs.ai.length === 0) return "no AI routes";
    return r.backs.ai.every((k) => MANAGER_AI_ROUTES[k]?.length) ? null : "AI route not allow-listed";
  }
  if (typeof r.backs === "object" && "relay" in r.backs) return r.backs.relay.length ? null : "no Relay writes";
  return "wired without backing";
}

describe("FANVUE_CONTROLS invariants", () => {
  const rows = FANVUE_CONTROLS.map((r) => ({ r, s: controlStatus(r) }));

  it("ids are unique and feature ids start with their page", () => {
    const ids = FANVUE_CONTROLS.map((r) => r.id);
    expect(ids.length).toBe(new Set(ids).size);
    for (const r of FANVUE_CONTROLS) expect(r.id.startsWith(`${r.page}#`)).toBe(true);
  });

  it("greyed and hidden rows carry a reason; Not wired rows a park", () => {
    for (const { r, s } of rows) {
      if (s.status === "wired") continue;
      expect(s.reason, r.id).toMatch(/\S/);
      if (s.status === "greyed" && s.kind === "not_wired") expect(["writes", "relay"], r.id).toContain(s.park);
    }
  });

  it.each([
    ["reads", row({ backs: ["chats"] }), null],
    ["no reads", row({ backs: [] }), "no reads"],
    ["unknown read", row({ backs: ["nope" as ReadName] }), "unknown read"],
    ["AI routes", row({ backs: { ai: ["copilot"] } }), null],
    ["no AI routes", row({ backs: { ai: [] } }), "no AI routes"],
    ["AI route not allow-listed", row({ backs: { ai: ["nope" as AiRouteKey] } }), "AI route not allow-listed"],
    ["Relay writes", row({ backs: { relay: ["POST /lists"] } }), null],
    ["no Relay writes", row({ backs: { relay: [] } }), "no Relay writes"],
    ["none on a page", row({ backs: "none" }), "none off the nav"],
    ["none on the nav", { ...row({ backs: "none" }), id: "nav#/settings", page: "nav" as const }, null],
    ["none on the shell", { ...row({ backs: "none" }), id: "shell#retry", page: "shell" as const }, null],
  ])("backing check: %s", (_k, r, want) => {
    expect(backingProblem(r)).toBe(want);
  });

  it("wired rows name existing reads; only nav hubs are backed by none", () => {
    for (const r of FANVUE_CONTROLS) expect(backingProblem(r), r.id).toBeNull();
  });

  it("every cap row backed by none is not shown by the current presentation", () => {
    const capped = FANVUE_CONTROLS.filter((r) => r.cap && r.backs === "none");
    expect(capped.length).toBeGreaterThan(0);
    for (const r of capped) expect(fanvuePresentation(r.cap!).mode, r.id).not.toBe("show");
  });

  it("every grade-none Gap feature (rows 30-32, 36) is greyed or hidden", () => {
    for (const cap of ["follow", "gif_search", "message_react", "pin_message", "payout_history"] as const) {
      const hits = rows.filter(({ r }) => r.cap === cap);
      expect(hits.length, cap).toBeGreaterThan(0);
      for (const { r, s } of hits) expect(["greyed", "hidden"], r.id).toContain(s.status);
    }
    expect(rows.filter(({ r }) => r.cap === "follow").map(({ r }) => r.id))
      .toEqual(["/messages?chat={chatUuid}#follow", "/messages?chat={chatUuid}#unfollow"]);
  });

  it("fanvueControl looks a row up and throws on an unknown id", () => {
    expect(fanvueControl("nav#/vault")).toEqual({ status: "wired" });
    expect(fanvueControl("nav#/feed").status).toBe("hidden");
    expect(fanvueControl("/messages?chat={chatUuid}#send")).toEqual({ status: "wired" });
    expect(fanvueControl("/messages?chat={chatUuid}#ppv-price")).toEqual(
      { status: "greyed", kind: "not_wired", reason: "read-only for now", park: "writes" },
    );
    expect(() => fanvueControl("nav#/nope" as ControlId)).toThrow(/nav#\/nope/);
  });
});

describe("controlText: plain English from the status kind and park", () => {
  const LACKS = "Fanvue's official API doesn't offer this";
  it.each<[string, ControlStatus, string | null]>([
    ["a Lack", { status: "greyed", kind: "lacks", reason: "platform_lacks:x" }, LACKS],
    ["a shared Lack", { status: "greyed", kind: "lacks", reason: "Fanvue has no message pinning" }, "Fanvue has no message pinning"],
    ["an Unproven cap", { status: "greyed", kind: "lacks", reason: "Not yet checked on Fanvue" }, "Not yet checked on Fanvue"],
    ["a Lack with a why", { status: "greyed", kind: "lacks", reason: "platform_lacks:x", why: "may reply" }, `${LACKS} · may reply`],
    ["a write", { status: "greyed", kind: "not_wired", reason: "read-only for now", park: "writes" }, "Read-only for now"],
    ["a missing Relay read", { status: "greyed", kind: "not_wired", reason: "no Relay route yet: posts", park: "relay" }, "Not built yet"],
    ["a missing Relay read with a why", { status: "greyed", kind: "not_wired", reason: "no Relay route yet: x", park: "relay", why: "may double-send" }, "Not built yet · may double-send"],
    ["wired", { status: "wired" }, null],
    ["hidden", { status: "hidden", reason: "fan-side" }, null],
  ])("%s", (_k, st, want) => {
    expect(controlText(st)).toBe(want);
  });

  it("every greyed Control table row gets plain text with no raw code", () => {
    for (const r of FANVUE_CONTROLS) {
      const st = controlStatus(r);
      if (st.status !== "greyed") continue;
      expect(controlText(st), r.id).not.toMatch(/platform_lacks:|not wired:|no Relay route/);
    }
  });

  it.each<[ControlId, string, string]>([
    ["/messages?chat={chatUuid}#block", "not_built:block", "Not yet checked on Fanvue"],
    ["/messages?chat={chatUuid}#restrict", "platform_lacks:restrict", "Fanvue has no restrict"],
  ])("shared cap %s: code in the reason, sentence in the text", (id, reason, text) => {
    expect(greyOf(fanvueControl(id))).toEqual({ reason, text });
  });

  it("a runtime refusal reads as the Lacks label", () => {
    expect(refusalText("platform_lacks:pin_message")).toBe(LACKS);
  });

  it.each<[string, ControlStatus, { reason: string; text: string } | null]>([
    ["a Lack with a why", { status: "greyed", kind: "lacks", reason: "platform_lacks:x", why: "may reply" }, { reason: "platform_lacks:x; may reply", text: `${LACKS} · may reply` }],
    ["a missing Relay read with a why", { status: "greyed", kind: "not_wired", reason: "no Relay route yet: x", park: "relay", why: "may double-send" }, { reason: "not wired: no Relay route yet: x; may double-send", text: "Not built yet · may double-send" }],
    ["a write", { status: "greyed", kind: "not_wired", reason: "read-only for now", park: "writes" }, { reason: "not wired: read-only for now", text: "Read-only for now" }],
    ["wired", { status: "wired" }, null],
    ["hidden", { status: "hidden", reason: "fan-side" }, null],
  ])("greyOf %s joins the why into the reason only", (_k, st, want) => {
    expect(greyOf(st)).toEqual(want);
  });
});

describe("nav rows match the Creator routes of docs/fanvue-mirror-routes.md", () => {
  const doc = readFileSync(join(__dirname, "../../docs/fanvue-mirror-routes.md"), "utf8");
  const section = doc.split("## Creator routes")[1].split("\n## ")[0];
  const docRoutes = new Set([...section.matchAll(/^\| `([^`]+)` \|/gm)].map((m) => m[1]));

  it("route set is equal", () => {
    const navRoutes = FANVUE_CONTROLS.filter((r) => r.page === "nav" && !("ours" in r)).map((r) => r.id.slice("nav#".length));
    expect(docRoutes.size).toBeGreaterThan(100);
    expect(new Set(navRoutes)).toEqual(docRoutes);
    expect(navRoutes.length).toBe(docRoutes.size);
  });
});

describe("Capability presentation", () => {
  it("area Lacks are disjoint from shared CAPABILITIES", () => {
    expect(AREA_LACKS.filter((n) => (platform.CAPABILITIES as readonly string[]).includes(n))).toEqual([]);
  });

  it("greys every area Lack with the Relay's lack_reason text", () => {
    expect([...AREA_LACKS].sort()).toEqual([
      "account_security", "affiliate", "agency_connect", "comment_controls", "drops", "growth_campaigns", "my_ai",
      "notification_settings", "payout_settings", "pixel_tracking", "privacy_settings", "profile_settings", "rewards",
    ]);
    for (const cap of AREA_LACKS) expect(fanvuePresentation(cap)).toEqual({ mode: "grey", reason: `platform_lacks:${cap}` });
  });

  it("capture Lacks are disjoint from shared CAPABILITIES and grey with the Relay's lack_reason text", () => {
    expect([...CAPTURE_LACKS].sort()).toEqual([
      "can_earn", "chat_filter", "chat_row_price", "dynamic_lists", "hide_vault_media", "message_price", "notifications_payout",
      "online_visibility", "profile_location", "profile_website", "send_eligibility", "tips_toggle", "verified_badge",
    ]);
    expect(CAPTURE_LACKS.filter((n) => (platform.CAPABILITIES as readonly string[]).includes(n))).toEqual([]);
    for (const cap of CAPTURE_LACKS) expect(fanvuePresentation(cap)).toEqual({ mode: "grey", reason: `platform_lacks:${cap}` });
  });

  it.each([
    ["dynamic_lists", ["/lists#new-smart", "nav#/lists/smart/{uuid}", "nav#/lists/smart/new", "nav#/lists/smart/new/preview"]],
    ["chat_filter", ["/messages#filter-online"]],
    ["chat_row_price", ["/messages#row-price"]],
    ["send_eligibility", ["/messages#cannot-send"]],
    ["message_price", ["/messages?chat={chatUuid}#message-price"]],
    ["verified_badge", ["/{username}#verified"]],
    ["profile_location", ["/myprofile/edit/profile-info#location"]],
    ["profile_website", ["/myprofile/edit/profile-info#website"]],
    ["online_visibility", ["/settings/account/info#online-status"]],
    ["tips_toggle", ["/settings/account/info#tips"]],
    ["can_earn", ["/settings/account/info#earning"]],
    ["notifications_payout", ["/notifications/{type}#payouts"]],
    ["hide_vault_media", ["/vault#hide"]],
  ] as const)("a field or list the capture lacks greys its controls: %s", (cap, ids) => {
    expect(FANVUE_CONTROLS.filter((r) => r.cap === cap).map((r) => r.id).sort()).toEqual([...ids].sort());
    for (const id of ids) expect(fanvueControl(id)).toEqual({ status: "greyed", kind: "lacks", reason: `platform_lacks:${cap}` });
  });

  it("fan search and the list filter are wired; Online greys and Priority hides without a read", () => {
    expect(fanvueControl("/messages#search")).toEqual({ status: "wired" });
    expect(fanvueControl("/messages#filter-list")).toEqual({ status: "wired" });
    expect(FANVUE_CONTROLS.find((r) => r.id === "/messages#search")?.label).toBe("Fan search");
    for (const id of ["/messages#filter-online", "/messages#filter-priority"] as const) {
      expect(FANVUE_CONTROLS.find((r) => r.id === id)?.backs, id).toBe("none");
    }
    expect(fanvueControl("/messages#filter-online")).toMatchObject({ status: "greyed", kind: "lacks" });
    expect(fanvueControl("/messages#filter-priority")).toEqual({ status: "hidden", reason: "Fanvue has no priority filter" });
  });

  it("smart lists, custom lists and the unread badge stay wired", () => {
    expect(fanvueControl("nav#/lists/{smartList}")).toEqual({ status: "wired" });
    expect(fanvueControl("nav#/lists/custom/{uuid}")).toEqual({ status: "wired" });
    expect(fanvueControl("/home#unread")).toEqual({ status: "wired" });
  });

  it("vault upload and folder writes are wired; Delete media stays read-only", () => {
    for (const id of [
      "/vault#upload", "/vault#folder-create", "/vault#folder-rename", "/vault#folder-delete", "/vault#media-add", "/vault#media-remove",
    ] as const) {
      expect(fanvueControl(id), id).toEqual({ status: "wired" });
    }
    expect(fanvueControl("/vault#delete")).toEqual({ status: "greyed", kind: "not_wired", reason: "read-only for now", park: "writes" });
  });

  it("list writes are wired; New smart list stays greyed for dynamic lists", () => {
    for (const id of ["/lists#create", "/lists#rename", "/lists#delete", "/lists/custom/{uuid}#members-add", "/lists/custom/{uuid}#remove"] as const) {
      expect(fanvueControl(id), id).toEqual({ status: "wired" });
    }
    expect(fanvueControl("/lists#new-smart")).toEqual({ status: "greyed", kind: "lacks", reason: "platform_lacks:dynamic_lists" });
  });

  it("a 501 dynamic_lists refusal greys the dynamic-list controls with its reason; smart list controls stay live", async () => {
    const refusal = readFailure(await fixtureFanvueReads({ listUsers: { lacks: "dynamic_lists" } }).listUsers(700000000300009).catch((e: unknown) => e));
    expect(refusal).toEqual({ kind: "lacks", reason: "platform_lacks:dynamic_lists" });
    for (const id of ["nav#/lists/smart/{uuid}", "nav#/lists/smart/new", "nav#/lists/smart/new/preview"] as const) {
      const { result } = renderHook(() => useManagerControl(id, { refusal }));
      expect(result.current?.greyed, id).toBe(true);
      expect(result.current?.props, id).toMatchObject({ "aria-disabled": "true", "data-oi-reason": "platform_lacks:dynamic_lists", title: "Fanvue's official API doesn't offer this" });
    }
    const { result } = renderHook(() => useManagerControl("nav#/lists/{smartList}"));
    expect(result.current?.greyed).toBe(false);
    expect(result.current?.props).not.toHaveProperty("aria-disabled");
  });

  it("Manager-only feature Lacks are disjoint from shared CAPABILITIES and grey locally", () => {
    expect([...FEATURE_LACKS].sort()).toEqual(["message_react", "payout_history"]);
    expect(FEATURE_LACKS.filter((n) => (platform.CAPABILITIES as readonly string[]).includes(n))).toEqual([]);
    for (const cap of FEATURE_LACKS) expect(fanvuePresentation(cap)).toEqual({ mode: "grey", reason: `platform_lacks:${cap}` });
  });

  const NOT_CHECKED = "Not yet checked on Fanvue";
  const SHARED: Record<platform.Capability, Presentation & { kind?: string }> = {
    renewal_state: { mode: "grey", kind: "lacks", reason: "Fanvue has no renewal state" },
    pin_message: { mode: "grey", kind: "lacks", reason: "Fanvue has no message pinning" },
    mark_unread: { mode: "show" },
    restrict: { mode: "grey", kind: "lacks", reason: "Fanvue has no restrict" },
    block: { mode: "grey", kind: "unproven", reason: NOT_CHECKED },
    chat_search: { mode: "grey", kind: "lacks", reason: "Fanvue has no in-thread message search" },
    chat_media: { mode: "show" },
    vault_remove: { mode: "hide", kind: "unproven", reason: NOT_CHECKED },
    mass_message: { mode: "grey", kind: "unproven", reason: NOT_CHECKED },
    mass_history: { mode: "hide", kind: "unproven", reason: NOT_CHECKED },
    discount: { mode: "grey", kind: "unproven", reason: NOT_CHECKED },
    native_templates: { mode: "hide", kind: "unproven", reason: NOT_CHECKED },
    filter_tips: { mode: "hide", kind: "lacks", reason: "Fanvue has no tips filter" },
    filter_priority: { mode: "hide", kind: "lacks", reason: "Fanvue has no priority filter" },
    filter_folders: { mode: "show" },
    rich_text: { mode: "hide", kind: "lacks", reason: "Fanvue has no rich text" },
    notifications_read: { mode: "hide", kind: "lacks", reason: "Fanvue has no notification read marking" },
    subscriber_chart: { mode: "show" },
    fan_activity: { mode: "show" },
    native_welcome: { mode: "grey", kind: "lacks", reason: "This app can't read Fanvue's welcome settings" },
    locked_text: { mode: "grey", kind: "lacks", reason: "Fanvue has no locked text" },
    tagged_users: { mode: "grey", kind: "lacks", reason: "Fanvue has no tagged users" },
    like_message: { mode: "grey", kind: "lacks", reason: "Fanvue has no message likes" },
    delete_chat: { mode: "grey", kind: "lacks", reason: "Fanvue has no chat delete" },
    gif_search: { mode: "grey", kind: "lacks", reason: "Fanvue has no GIF search" },
    follow: { mode: "grey", kind: "lacks", reason: "Fanvue has no follow" },
    ready_made_mass: { mode: "grey", kind: "unproven", reason: NOT_CHECKED },
    posts: { mode: "grey", kind: "unproven", reason: NOT_CHECKED },
    stories: { mode: "grey", kind: "unproven", reason: NOT_CHECKED },
    scheduled_mass: { mode: "grey", kind: "lacks", reason: "Fanvue picks a scheduled mass's recipients again at send time, after our audience check" },
    online_subscribers: { mode: "hide", kind: "lacks", reason: "Fanvue has no online subscriber count" },
    notifications: { mode: "show" },
    mark_read: { mode: "show" },
    fan_profile: { mode: "hide", kind: "unproven", reason: NOT_CHECKED },
    send: { mode: "show" },
    accept_consent: { mode: "hide", kind: "lacks", reason: "Fanvue has no consent prompts" },
    reply_to_message_id: { mode: "hide", kind: "lacks", reason: "Fanvue has no message replies" },
    media_files: { mode: "show" },
  };
  it.each(platform.CAPABILITIES.map((c) => [c, SHARED[c]] as const))("shared %s delegates to the Fanvue platform row", (cap, want) => {
    expect(fanvuePresentation(cap)).toEqual(want);
  });

  it("a live-wired row is never hidden or greyed by its cap", () => {
    for (const r of FANVUE_CONTROLS) {
      if (typeof r.backs === "object" && "relay" in r.backs) expect(controlStatus(r), r.id).toEqual({ status: "wired" });
    }
  });
});
