import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, renderHook } from "@testing-library/react";
import { QueryClient } from "@tanstack/react-query";

const relayGet = vi.fn();
vi.mock("@/lib/relay", () => ({ relay: { get: (...args: unknown[]) => relayGet(...args) } }));
const { osNotifySpy, push } = vi.hoisted(() => ({ osNotifySpy: vi.fn(async () => true), push: { live: false } }));
vi.mock("@/lib/osNotify", () => ({ osNotify: osNotifySpy }));
vi.mock("@/lib/webPush", () => ({ isPushLive: () => push.live }));

import { DEFAULT_NOTIF_SETTINGS, clearNotifHistory, readNotifHistory, type NotifSettings } from "@/lib/notifSettings";
import { ofUserNameKey } from "@/hooks/useOFUser";
import { notificationHref } from "@/lib/notificationLink";
import type { ChatTarget } from "@/hooks/useInboxRealtime";
import wsToasts from "@/lib/__fixtures__/of/ws-toasts.json";
import {
  MAX_SEEN_IDS,
  MAX_TOASTS_VISIBLE,
  TOAST_TTL_MS,
  chatBump,
  claimUnseen,
  deliverDecision,
  deliverPushNotice,
  dismissToast,
  dmArrival,
  extractAvatarFromHtml,
  extractUsernameFromHtml,
  mirrorNotification,
  patchToastHref,
  pingNotification,
  purchaseArrival,
  pushArrival,
  pushToast,
  MISS_TTL_MS,
  namedArrival,
  nameLateToasts,
  resolveUsernameId,
  seedName,
  toastArrival,
  useToastStack,
  type Arrival,
  type Toast,
} from "./toastStore";
import { relayNow, setRelayOffset } from "@/lib/ageClock";
import { alertFresh, saleSoundFresh } from "@/lib/alertFresh";


describe("claimUnseen", () => {
  it.each([
    [[["c1", "1"], ["c1", "1"]], [true, false]],
    [[["c2", "1"], ["c3", "1"]], [true, true]],
    [[["c4", "1"], ["c4", "2"], ["c4", "1"]], [true, true, false]],
  ])("%j → %j", (claims, want) => {
    expect(claims.map(([aid, id]) => claimUnseen(aid, id))).toEqual(want);
  });

  it("evicts the oldest ids past MAX_SEEN_IDS", () => {
    for (let i = 0; i <= MAX_SEEN_IDS; i++) expect(claimUnseen("evict", String(i))).toBe(true);
    expect(claimUnseen("evict", "1")).toBe(false);
    expect(claimUnseen("evict", "0")).toBe(true);
  });
});

function toast(accountId: string | null, id: string, over: Partial<Toast> = {}): Toast {
  return {
    id, accountId, typeKey: null, rawType: "", user: null, text: id,
    createdAt: 0, bubble: false, href: null, expiresAt: Date.now() + TOAST_TTL_MS, ...over,
  };
}

describe("toast stack", () => {
  beforeEach(() => { vi.useFakeTimers(); });
  afterEach(() => {
    act(() => { vi.runAllTimers(); });
    vi.useRealTimers();
  });
  const ids = (ts: Toast[]) => ts.map((t) => `${t.accountId}:${t.id}`);

  it("dedupes per account + id, and dismiss is scoped to the account", () => {
    const { result } = renderHook(() => useToastStack());
    act(() => {
      pushToast(toast("a", "1"));
      pushToast(toast("a", "1"));
      pushToast(toast("b", "1"));
      pushToast(toast(null, "1"));
    });
    expect(ids(result.current)).toEqual(["a:1", "b:1", "null:1"]);
    act(() => dismissToast("a", "1"));
    expect(ids(result.current)).toEqual(["b:1", "null:1"]);
    act(() => dismissToast(null, "1"));
    expect(ids(result.current)).toEqual(["b:1"]);
  });

  it(`keeps the newest ${MAX_TOASTS_VISIBLE} and expires each after its TTL`, () => {
    const { result } = renderHook(() => useToastStack());
    act(() => { for (let i = 0; i < MAX_TOASTS_VISIBLE + 1; i++) pushToast(toast("cap", String(i))); });
    expect(result.current).toHaveLength(MAX_TOASTS_VISIBLE);
    expect(result.current[0].id).toBe("1");
    act(() => { vi.advanceTimersByTime(TOAST_TTL_MS - 1); });
    expect(result.current).toHaveLength(MAX_TOASTS_VISIBLE);
    act(() => { vi.advanceTimersByTime(1); });
    expect(result.current).toHaveLength(0);
  });

  it("patchToastHref patches only that account's card", () => {
    const { result } = renderHook(() => useToastStack());
    act(() => { pushToast(toast("p1", "9")); pushToast(toast("p2", "9")); });
    act(() => patchToastHref("p2", "9", "/chat/42"));
    expect(result.current.map((t) => t.href)).toEqual([null, "/chat/42"]);
  });
});

describe("resolveUsernameId", () => {
  beforeEach(() => { relayGet.mockReset(); });

  it("concurrent lookups for one username share one request, and the id is kept as sent", async () => {
    let release!: (v: unknown) => void;
    relayGet.mockReturnValueOnce(new Promise((r) => { release = r; }));
    const qc = new QueryClient();
    const a = resolveUsernameId("r1", "jim", qc);
    const b = resolveUsernameId("r1", "jim", qc);
    release({ id: "900805852249276416", name: "Jim", username: "jim" });
    expect(await Promise.all([a, b])).toEqual(["900805852249276416", "900805852249276416"]);
    expect(relayGet).toHaveBeenCalledTimes(1);
    expect(relayGet).toHaveBeenCalledWith("/api/of/v2/users/jim", { accountId: "r1" });
    expect(qc.getQueryData(ofUserNameKey("r1", "900805852249276416"))).toMatchObject({ name: "Jim" });
    // Cached: no second read.
    expect(await resolveUsernameId("r1", "jim", qc)).toBe("900805852249276416");
    expect(relayGet).toHaveBeenCalledTimes(1);
  });

  it.each([
    ["a failed read", () => relayGet.mockRejectedValueOnce(new Error("502"))],
    ["a reply with no valid id", () => relayGet.mockResolvedValueOnce({ id: null, username: "x" })],
  ])("%s is null, cached for MISS_TTL_MS (the lane asks every frame), then read again", async (_label, arrange) => {
    const now = vi.spyOn(Date, "now").mockReturnValue(1_000_000);
    try {
      const qc = new QueryClient();
      const aid = `r-${_label}`;
      arrange();
      expect(await resolveUsernameId(aid, "ann", qc)).toBeNull();
      now.mockReturnValue(1_000_000 + MISS_TTL_MS - 1);
      expect(await resolveUsernameId(aid, "ann", qc)).toBeNull();
      expect(relayGet).toHaveBeenCalledTimes(1);
      now.mockReturnValue(1_000_000 + MISS_TTL_MS);
      relayGet.mockResolvedValueOnce({ id: 77, username: "ann" });
      expect(await resolveUsernameId(aid, "ann", qc)).toBe(77);
      expect(relayGet).toHaveBeenCalledTimes(2);
    } finally {
      now.mockRestore();
    }
  });

  it("is scoped per account: one username on two Creators is two fans", async () => {
    const qc = new QueryClient();
    relayGet.mockResolvedValueOnce({ id: 1 }).mockResolvedValueOnce({ id: 2 });
    expect(await resolveUsernameId("s1", "sam", qc)).toBe(1);
    expect(await resolveUsernameId("s2", "sam", qc)).toBe(2);
  });

  it("reads from RQ of-user cache, clears on identity switch (qc.clear()), and recovers on reload", async () => {
    const qc = new QueryClient();
    relayGet.mockResolvedValueOnce({ id: 42, username: "kate" });
    expect(await resolveUsernameId("c1", "kate", qc)).toBe(42);
    expect(await resolveUsernameId("c1", "kate", qc)).toBe(42);
    expect(relayGet).toHaveBeenCalledTimes(1);

    qc.clear();
    relayGet.mockResolvedValueOnce({ id: 43, username: "kate" });
    expect(await resolveUsernameId("c1", "kate", qc)).toBe(43);
    expect(relayGet).toHaveBeenCalledTimes(2);

    const reloaded = new QueryClient();
    relayGet.mockResolvedValueOnce({ id: 44, username: "kate" });
    expect(await resolveUsernameId("c1", "kate", reloaded)).toBe(44);
    reloaded.clear();
  });
});

describe("deliverDecision", () => {
  const base: NotifSettings = {
    ...DEFAULT_NOTIF_SETTINGS,
    enabled: true,
    toast: { ...DEFAULT_NOTIF_SETTINGS.toast, tip: true, message: true, favorited: false },
    bubble: { ...DEFAULT_NOTIF_SETTINGS.bubble, tip: true, message: false },
  };
  const arrival = (over: Partial<Arrival>): Arrival => ({
    id: "n1", accountId: "acc", typeKey: "tip", rawType: "tip", user: { id: 5, name: "Jim" },
    text: "sent you a $5 tip", createdMs: 1_000, href: "/chat/5?refresh=media", ...over,
  });

  it.each([
    ["master off mutes", { ...base, enabled: false }, arrival({}), false, false],
    ["type toggled off mutes", base, arrival({ typeKey: "favorited" }), false, false],
    ["type on with bubble", base, arrival({}), true, true],
    ["type on, no bubble", base, arrival({ typeKey: "message" }), true, false],
    ["unknown type pings, never bubbles", base, arrival({ typeKey: null, rawType: "odd" }), true, false],
  ] as const)("%s", (_l, settings, n, toasts, bubble) => {
    const t = deliverDecision(settings, n, 50_000);
    expect(t !== null).toBe(toasts);
    if (t) {
      expect(t).toEqual({
        id: n.id, accountId: n.accountId, typeKey: n.typeKey, rawType: n.rawType, user: n.user,
        text: n.text, createdAt: n.createdMs, bubble, href: n.href, expiresAt: 50_000 + TOAST_TTL_MS,
      });
    }
  });

});

describe("mirrorNotification + pingNotification: history always, pings gated", () => {
  beforeEach(() => { vi.useFakeTimers(); window.localStorage.clear(); clearNotifHistory(); });
  afterEach(() => {
    act(() => { vi.runAllTimers(); });
    vi.useRealTimers();
  });
  const settings: NotifSettings = {
    ...DEFAULT_NOTIF_SETTINGS, enabled: true, osPing: false,
    toast: { ...DEFAULT_NOTIF_SETTINGS.toast, tip: true },
  };
  const arrival = (): Arrival => ({
    id: "d1", accountId: "deliver", typeKey: "tip", rawType: "tip", user: { id: 5, name: "Jim" },
    text: "sent you a $5 tip", historyText: "<b>sent</b> you a $5 tip", createdMs: Date.now(), href: null,
  });

  it.each([
    ["muted (master off)", { ...settings, enabled: false }, false],
    ["muted (type off)", { ...settings, toast: { ...settings.toast, tip: false } }, false],
    ["on", settings, true],
  ] as const)("%s: the history row is written either way", (_l, s, toasts) => {
    const { result } = renderHook(() => useToastStack());
    const arrived = vi.fn();
    window.addEventListener("chatterly:notif-arrived", arrived);
    act(() => { mirrorNotification(arrival()); pingNotification(s, arrival()); });
    window.removeEventListener("chatterly:notif-arrived", arrived);
    expect(readNotifHistory().deliver?.map((r) => [r.id, r.text])).toEqual([["d1", "<b>sent</b> you a $5 tip"]]);
    expect(result.current.map((t) => t.id)).toEqual(toasts ? ["d1"] : []);
    expect(arrived).toHaveBeenCalledTimes(toasts ? 1 : 0);
  });
});

describe("extract*FromHtml", () => {
  const html = '<a href="https://onlyfans.com/jim.b"><img class="a" src="https://x/av.jpg"></a> liked';
  it.each([
    [html, "https://x/av.jpg", "jim.b"],
    ['<a href="https://www.onlyfans.com/ann">', null, "ann"],
    ["no tags", null, null],
    [undefined, null, null],
  ])("%j", (raw, avatar, username) => {
    expect(extractAvatarFromHtml(raw)).toBe(avatar);
    expect(extractUsernameFromHtml(raw)).toBe(username);
  });
});

describe("toastArrival: who the toast is from", () => {
  const NOW = 9_000;
  const html = '<a href="https://onlyfans.com/htmluser"><img src="https://x/html.jpg"></a> liked your post';
  const related = { id: 11, name: "Rel", username: "rel", avatar: "rel.jpg", avatarThumbs: { c144: "rel144.jpg" } };
  const repl = {
    "{RELATED_USER_ID}": "22", "{RELATED_USER_NAME}": "Repl",
    "{RELATED_USER_LOGIN}": "repl", "{RELATED_USER_AVATAR}": "repl.jpg",
  };
  const from = { id: 33, name: "From", username: "from", avatar: "from.jpg" };
  const recipient = { id: 44, name: "Model", username: "model", avatar: "model.jpg" };
  const raw = (over: Record<string, unknown>) => ({ id: 7, type: "favorited", text: html, ...over });

  it.each([
    ["relatedUser beats all; c144 thumb beats avatar",
      { data: { relatedUser: related, replacements: repl }, fromUser: from, user: recipient },
      { id: 11, name: "Rel", username: "rel", avatar: "rel144.jpg" }],
    ["relatedUser c50 then avatar",
      { data: { relatedUser: { ...related, avatarThumbs: { c50: "rel50.jpg" } } } },
      { id: 11, name: "Rel", username: "rel", avatar: "rel50.jpg" }],
    ["replacements next (id parsed to a number)",
      { data: { replacements: repl }, fromUser: from, user: recipient },
      { id: 22, name: "Repl", username: "repl", avatar: "repl.jpg" }],
    ["a non-numeric replacement id falls through to fromUser's",
      { data: { replacements: { ...repl, "{RELATED_USER_ID}": "abc" } }, fromUser: from },
      { id: 33, name: "Repl", username: "repl", avatar: "repl.jpg" }],
    ["a numeric-string relatedUser id is kept as a number",
      { data: { relatedUser: { ...related, id: "11" } } },
      { id: 11, name: "Rel", username: "rel", avatar: "rel144.jpg" }],
    ["fromUser next",
      { fromUser: from, user: recipient },
      { id: 33, name: "From", username: "from", avatar: "from.jpg" }],
    ["HTML next for username/avatar; the recipient only for the name, never the id",
      { user: recipient },
      { id: undefined, name: "Model", username: "htmluser", avatar: "https://x/html.jpg" }],
    ["recipient's username when the HTML has none",
      { text: "liked", user: recipient },
      { id: undefined, name: "Model", username: "model", avatar: undefined }],
  ] as const)("%s", (_l, over, user) => {
    expect(toastArrival("acc", raw(over), NOW)?.user).toEqual(user);
  });

  it.each([
    [null], ["x"], [{ type: "tip" }], [{ id: null }],
  ])("%j has no id: null", (r) => {
    expect(toastArrival("acc", r, NOW)).toBeNull();
  });

  it("text falls back description → title, replacements render, createdAt falls back to now", () => {
    const a = toastArrival("acc", { id: 1, type: "tip", title: "{RELATED_USER_NAME} <b>tipped</b>", data: { replacements: repl } }, NOW)!;
    expect(a).toMatchObject({
      id: "1", accountId: "acc", typeKey: "tip", rawType: "tip", text: "Repl tipped",
      historyText: "{RELATED_USER_NAME} <b>tipped</b>", replacePairs: repl, createdMs: NOW,
    });
    expect(toastArrival("acc", { id: 1, description: "d", createdAt: "bad" }, NOW)).toMatchObject({ text: "d", createdMs: NOW, rawType: "" });
    expect(toastArrival("acc", { id: 1, text: "t", description: "d", createdAt: "2026-10-31T00:00:00Z" }, NOW))
      .toMatchObject({ text: "t", createdMs: Date.parse("2026-10-31T00:00:00Z") });
    expect(toastArrival("acc", { id: 1, text: "{A}", replacePairs: { "{A}": "b" } }, NOW)).toMatchObject({ text: "b", replacePairs: { "{A}": "b" } });
  });

  it.each([
    ["tip", true], ["purchases", true], ["message", false], ["favorited", false],
  ])("%s deep-links with ?refresh=media: %s", (type, refresh) => {
    const a = toastArrival("acc", { id: 1, type, fromUser: from }, NOW)!;
    expect(a.href).toBe(notificationHref("acc", a.user, { refresh }));
    expect(a.href!.includes("refresh=media")).toBe(refresh);
  });
});

describe("toastArrival: live OF WS toasts as the relay slims them", () => {
  const NOW = 9_000;
  const [, sub, trial, tipLinked, tipUnlinked] = wsToasts.slim;
  it.each([
    ["new subscriber", sub, { typeKey: "subscribed", newSubscriber: true, createdMs: NOW }],
    ["new subscriber from a trial", trial, { typeKey: "subscribed", newSubscriber: true, createdMs: NOW }],
    ["tip naming its chat message", tipLinked, { typeKey: "tip", id: "m7700123", ids: ["m7700123", "516903"], createdMs: NOW }],
    ["tip with a bare chat link", tipUnlinked, { typeKey: "tip", id: "516904", createdMs: NOW }],
  ] as const)("%s", (_l, row, want) => {
    expect(toastArrival("acc", row, NOW)).toMatchObject(want);
  });
});

describe("chatBump", () => {
  const env = (b: unknown, aid: unknown = "100") => ({ __account_id: aid, chat_bumped: b });
  const base = { fan_id: "777", message_id: "5001", was_unread: false, created_at: "2026-12-12T10:00:00Z" };
  it.each([
    ["a DM badge", env(base), { accountId: "100", fanId: 777, messageId: "5001", createdAt: "2026-12-12T10:00:00Z", isTip: false }],
    ["a tip badge", env({ ...base, is_tip: true }), { accountId: "100", fanId: 777, messageId: "5001", createdAt: "2026-12-12T10:00:00Z", isTip: true }],
    ["no created_at", env({ ...base, created_at: null }), { accountId: "100", fanId: 777, messageId: "5001", createdAt: undefined, isTip: false }],
    ["is_tip not literally true", env({ ...base, is_tip: "yes" }), { accountId: "100", fanId: 777, messageId: "5001", createdAt: "2026-12-12T10:00:00Z", isTip: false }],
    ["no account", env(base, ""), null],
    ["no body", env(undefined), null],
    ["numeric fan id", env({ ...base, fan_id: 777 }), null],
    ["bad fan id", env({ ...base, fan_id: "abc" }), null],
    ["empty message id", env({ ...base, message_id: "" }), null],
    ["numeric message id", env({ ...base, message_id: 5001 }), null],
  ] as const)("%s", (_l, e, want) => {
    expect(chatBump(e)).toEqual(want);
  });
});

describe("dmArrival", () => {
  const target = (msg: Partial<ChatTarget["msg"]>): ChatTarget => ({
    accountId: "acc", fanId: 5, isOutbound: false, fromId: 5,
    msg: { id: 100, fromUser: { id: 5, name: "", username: "jim", avatar: "a.jpg" }, ...msg },
  });
  it.each([
    ["text rendered", { text: " <p>hey</p> " }, "hey", "<p>hey</p>"],
    ["media only", { text: "", mediaCount: 2 }, "Sent you media", "Sent you media"],
    ["empty", {}, "Sent you a message", "Sent you a message"],
  ] as const)("%s", (_l, msg, text, historyText) => {
    const a = dmArrival(target(msg), "onlyfans", 9_000);
    const user = { id: 5, name: "", username: "jim", avatar: "a.jpg" };
    expect(a).toEqual({
      id: "m100", accountId: "acc", typeKey: "message", rawType: "message",
      user, text, historyText, createdMs: 9_000, href: notificationHref("acc", user),
    });
    expect(a.href).not.toContain("refresh=media");
  });
});

describe("dmArrival: a tip", () => {
  const target = (msg: Partial<ChatTarget["msg"]>): ChatTarget => ({
    accountId: "acc", fanId: 5, isOutbound: false, fromId: 5,
    msg: { id: 100, isTip: true, price: 0, fromUser: { id: 5, name: "Jim" }, ...msg },
  });
  it.each([
    ["tipAmount in dollars", { tipAmount: 5 }, "Tipped you $5"],
    ["cents kept", { tipAmount: 7.5, text: "<p>for you</p>" }, "Tipped you $7.50"],
    ["no tipAmount: price", { price: 3 }, "Tipped you $3"],
    ["no amount", {}, "Sent you a tip"],
  ] as const)("%s", (_l, msg, text) => {
    const a = dmArrival(target(msg), "onlyfans", 9_000);
    expect(a).toMatchObject({ id: "m100", typeKey: "tip", rawType: "tip", text, historyText: text });
    expect(a.href).toBe(notificationHref("acc", { id: 5, name: "Jim" }, { refresh: true }));
  });
});

describe("namedArrival: the name the chat list shows", () => {
  const target: ChatTarget = {
    accountId: "acc", fanId: 5, isOutbound: false, fromId: 5,
    msg: { id: 100, text: "yo", fromUser: { id: 5, name: "Easton" } },
  };
  it.each([
    ["cached nickname wins over the frame's OF name", { id: 5, name: "Easton", customNickname: "Patrick" }, "Patrick"],
    ["cached OF displayName wins", { id: 5, name: "Easton", displayName: "Pat" }, "Pat"],
    ["nothing cached: the frame's", undefined, "Easton"],
  ] as const)("%s", (_l, cached, want) => {
    const qc = new QueryClient();
    if (cached) qc.setQueryData(ofUserNameKey("acc", 5), cached);
    const a = namedArrival(qc, dmArrival(target, "onlyfans", 9_000));
    expect(a.user.name).toBe(want);
    expect(a.href).toBe(notificationHref("acc", { id: 5, name: want }));
  });

  it.each([
    [{ name: "Old name" }, target.msg.fromUser, "Easton"],
    [{ displayName: "Old label", customNickname: "CRM" }, { id: 5, displayName: "Live label" }, "Live label"],
    [{ name: "Old name" }, { id: 5, username: "handle" }, "Old name"],
  ] as const)("ranks DM frame and cached fields consistently with Web Push (%s, %s)", (cached, fromUser, want) => {
    const qc = new QueryClient();
    qc.setQueryData(ofUserNameKey("acc", 5), { id: 5, ...cached });
    const arrival = namedArrival(qc, dmArrival({ ...target, msg: { ...target.msg, fromUser } }, "onlyfans"));
    expect(arrival.user.name).toBe(want);
    expect(arrival.href).toBe(notificationHref("acc", { id: 5, name: want }));
  });

  it("a frame with only the fan's id never blanks the cached name", () => {
    const qc = new QueryClient();
    qc.setQueryData(ofUserNameKey("acc", 5), { id: 5, name: "Danny", username: "u5", avatar: "a.jpg" });
    seedName(qc, "acc", 5, {});
    expect(qc.getQueryData(ofUserNameKey("acc", 5))).toMatchObject({ name: "Danny", username: "u5", avatar: "a.jpg" });
    seedName(qc, "acc", 5, { name: "Dan" });
    expect(qc.getQueryData(ofUserNameKey("acc", 5))).toMatchObject({ name: "Dan", username: "u5" });
  });
});

describe("cold Fansly / Privacy names come from the exact account's rows", () => {
  const SNOW = "900038385793998848";
  const dmFrom = (accountId: string, fanId: string | number): ChatTarget => ({
    accountId, fanId, isOutbound: false, fromId: fanId, msg: { id: 7, text: "oi", fromUser: { id: fanId } },
  });
  const chats = (rows: { aid: string; id: string | number; name: string }[]) => ({
    pages: [{ rows: rows.map((r) => ({ __accountId: r.aid, withUser: { id: r.id, name: r.name }, lastMessage: null })) }],
    pageParams: [0],
  });

  it("Fansly snowflake: the chat-list row's name, id kept as a string", () => {
    const qc = new QueryClient();
    qc.setQueryData(["chats", "all", "fansly-a"], chats([{ aid: "fansly-a", id: SNOW, name: "Snow Fan" }]));
    const a = namedArrival(qc, dmArrival(dmFrom("fansly-a", SNOW), "fansly", 9_000));
    expect(a.user).toMatchObject({ id: SNOW, name: "Snow Fan" });
    expect(a.href).toContain(`/${SNOW}?`);
  });

  it("Privacy: the fan row merged under the numeric id names the string-id frame", () => {
    const qc = new QueryClient();
    qc.setQueryData(ofUserNameKey("priv-a", 10000001), { id: 10000001, name: "Joao" });
    expect(namedArrival(qc, dmArrival(dmFrom("priv-a", "10000001"), "privacy", 9_000)).user.name).toBe("Joao");
  });

  it("same fan id on two accounts: each gets its own name", () => {
    const qc = new QueryClient();
    qc.setQueryData(["chats", "all", "a,b"], chats([
      { aid: "a", id: SNOW, name: "On A" }, { aid: "b", id: SNOW, name: "On B" },
    ]));
    qc.setQueryData(ofUserNameKey("b", 10000001), { id: 10000001, name: "Priv B" });
    expect(namedArrival(qc, dmArrival(dmFrom("a", SNOW), "fansly")).user.name).toBe("On A");
    expect(namedArrival(qc, dmArrival(dmFrom("b", SNOW), "fansly")).user.name).toBe("On B");
    expect(namedArrival(qc, dmArrival(dmFrom("a", "10000001"), "fansly")).user.name).toBeUndefined();
    expect(namedArrival(qc, dmArrival(dmFrom("b", "10000001"), "fansly")).user.name).toBe("Priv B");
  });

  it("a fan row landing after the toast names that account's card only", async () => {
    const qc = new QueryClient();
    const off = nameLateToasts(qc);
    const now = Date.now();
    for (const aid of ["priv-a", "priv-b"]) {
      const a = namedArrival(qc, dmArrival(dmFrom(aid, "10000001"), "privacy", now));
      pushToast(toast(aid, a.id, { user: a.user, href: a.href, expiresAt: now + TOAST_TTL_MS }));
    }
    const { result } = renderHook(() => useToastStack());
    act(() => { qc.setQueryData(ofUserNameKey("priv-a", 10000001), { id: 10000001, name: "Joao" }); });
    await act(async () => { await Promise.resolve(); });
    const card = (aid: string) => result.current.find((t) => t.accountId === aid && t.id === "m7");
    expect(card("priv-a")?.user).toMatchObject({ id: "10000001", name: "Joao" });
    expect(card("priv-a")?.href).toContain("fanTab=Joao");
    expect(card("priv-b")?.user?.name).toBeUndefined();
    off();
    dismissToast("priv-a", "m7");
    dismissToast("priv-b", "m7");
  });
});

describe("purchaseArrival", () => {
  it("uses the buyer's event name before cached OF names but after Creator labels", () => {
    const qc = new QueryClient();
    const a = purchaseArrival("acc", { notif_id: "777", fan_id: 9, name: "Fresh name" }, "onlyfans", 1);
    qc.setQueryData(ofUserNameKey("acc", 9), { id: 9, name: "Stale name" });
    expect(namedArrival(qc, a).user.name).toBe("Fresh name");
    qc.setQueryData(ofUserNameKey("acc", 9), { id: 9, name: "Stale name", customNickname: "CRM" });
    const named = namedArrival(qc, a);
    expect(named.user.name).toBe("CRM");
    expect(named.href).toContain("fanTab=CRM");
  });

  it.each([
    ["names the payer; cents formatted", { amount_cents: 2522, name: "Jim" }, { name: "Cached", username: "jc" }, "Jim", "Unlocked your PPV — $25.22"],
    ["no name: the cache's", { amount_cents: 0 }, { name: "Cached", username: "jc" }, "Cached", "Unlocked your PPV"],
    ["nothing cached", { amount_cents: Number.NaN }, null, undefined, "Unlocked your PPV"],
  ] as const)("%s", (_l, extra, cached, name, text) => {
    const qc = new QueryClient();
    if (cached) qc.setQueryData(ofUserNameKey("acc", 9), cached);
    const a = namedArrival(qc, purchaseArrival("acc", { notif_id: "777", fan_id: 9, created_at: "2026-10-31T00:00:00+00:00", ...extra }, "onlyfans", 1));
    expect(a).toMatchObject({
      id: "777", accountId: "acc", typeKey: "purchases", rawType: "purchases", text,
      user: { id: 9, name, username: cached?.username }, createdMs: Date.parse("2026-10-31T00:00:00Z"),
    });
    expect(a.href).toContain("refresh=media");
  });
});

describe("arrival clock: relay time, not the PC's", () => {
  afterEach(() => setRelayOffset(0));
  const zoneless = (ms: number) => new Date(ms).toISOString().replace("T", " ").replace(/\.\d+Z$/, "");

  it.each([
    ["toast, no createdAt", () => toastArrival("acc", { id: 1, type: "purchases", text: "t" })!],
    ["sale, no created_at", () => purchaseArrival("acc", { notif_id: "7", fan_id: 9 }, "onlyfans")],
  ] as const)("PC clock 10 min fast, %s: the sale sound still plays", (_l, make) => {
    setRelayOffset(10 * 60_000);
    const a = make();
    expect(Math.abs(a.createdMs - relayNow())).toBeLessThan(1000);
    expect(saleSoundFresh(a.createdMs)).toBe(true);
  });

  it("toast with zone-less UTC createdAt reads as UTC, so it is fresh", () => {
    const at = Date.now() - 60_000;
    const a = toastArrival("acc", { id: 1, type: "tip", text: "t", createdAt: zoneless(at) })!;
    expect(a.createdMs).toBe(Math.floor(at / 1000) * 1000);
    expect(alertFresh(a.createdMs)).toBe(true);
  });
});

describe("the OS ping: unfocused, and only while no push subscription is live", () => {
  beforeEach(() => { vi.useFakeTimers(); osNotifySpy.mockClear(); });
  afterEach(() => {
    act(() => { vi.runAllTimers(); });
    vi.useRealTimers();
    push.live = false;
    vi.restoreAllMocks();
  });
  const on: NotifSettings = { ...DEFAULT_NOTIF_SETTINGS, osPing: true };
  it.each([
    ["unfocused, no push", false, false, true, true],
    ["unfocused, push live: the service worker shows it", false, true, true, false],
    ["focused", true, false, true, false],
    ["OS ping off", false, false, false, false],
  ] as const)("%s", (label, focused, live, osPing, pings) => {
    vi.spyOn(document, "hasFocus").mockReturnValue(focused);
    push.live = live;
    const id = `p-${label}`;
    act(() => pingNotification({ ...on, osPing }, {
      id, accountId: "ping", typeKey: "tip", rawType: "tip", user: { id: 5, name: "Jim" },
      text: "Tipped you $5", createdMs: Date.now(), href: "/x",
    }));
    expect(osNotifySpy).toHaveBeenCalledTimes(pings ? 1 : 0);
    if (pings) expect(osNotifySpy).toHaveBeenCalledWith({ id: `ping:${id}`, title: "Jim", body: "Tipped you $5", href: "/x" });
  });
});

describe("pushArrival / deliverPushNotice: a push the service worker left to this page", () => {
  const payload = {
    v: 1, tag: "acc:m42", title: "Jim", body: "Tipped you $5", type: "tip", account_id: "acc",
    href: "/messages-pro/acc/5?refresh=media&fanTab=Jim", icon: "/icon.svg",
  };
  it.each([
    ["the lane's id, fan from the link", payload,
      { id: "m42", accountId: "acc", typeKey: "tip", rawType: "tip", text: "Tipped you $5", user: { id: 5, name: "Jim" }, createdMs: 7 }],
    ["the brand title names no one", { ...payload, title: "Inflowwww" }, { user: { id: 5, name: undefined } }],
    ["an off-site link is dropped", { ...payload, href: "//evil.example/x" }, { href: null, user: { id: undefined } }],
    ["a tag of another account", { ...payload, tag: "other:m42" }, null],
    ["no tag", { ...payload, tag: undefined }, null],
    ["not an object", "junk", null],
  ] as const)("%s", (_l, p, want) => {
    const a = pushArrival(p, 7);
    if (want === null) expect(a).toBeNull();
    else expect(a).toMatchObject(want);
  });

  describe("delivered through the lanes' dedupe", () => {
    beforeEach(() => { vi.useFakeTimers(); window.localStorage.clear(); clearNotifHistory(); });
    afterEach(() => { act(() => { vi.runAllTimers(); }); vi.useRealTimers(); });
    const on = () => ({ ...DEFAULT_NOTIF_SETTINGS, enabled: true });
    const inScope = (a: { accountId: string }) => a.accountId === "pn";
    it("a notice the lane already delivered is taken (acked) but dropped; a new one toasts once", () => {
      const { result } = renderHook(() => useToastStack());
      expect(claimUnseen("pn", "m1")).toBe(true);
      let took = false;
      act(() => { took = deliverPushNotice({ ...payload, tag: "pn:m1", account_id: "pn" }, on, inScope); });
      expect(took).toBe(true);
      expect(result.current.filter((t) => t.accountId === "pn")).toEqual([]);

      act(() => { deliverPushNotice({ ...payload, tag: "pn:m2", account_id: "pn" }, on, inScope); });
      act(() => { deliverPushNotice({ ...payload, tag: "pn:m2", account_id: "pn" }, on, inScope); });
      expect(result.current.filter((t) => t.accountId === "pn").map((t) => t.id)).toEqual(["m2"]);
      expect(claimUnseen("pn", "m2")).toBe(false);
    });

    it("a Creator the page does not take (takes=false), or no Creator: not taken (the worker shows it), nothing toasted or claimed", () => {
      const { result } = renderHook(() => useToastStack());
      let took = [true, true];
      act(() => {
        took = [
          deliverPushNotice({ ...payload, tag: "out:m3", account_id: "out" }, on, inScope),
          deliverPushNotice({ v: 1, tag: "test:1", title: "test" }, on, inScope),
        ];
      });
      expect(took).toEqual([false, false]);
      expect(result.current.filter((t) => t.accountId === "out")).toEqual([]);
      expect(claimUnseen("out", "m3")).toBe(true);
    });
  });
});

describe("windows on one stream, only the focused one also fed the Web Push", () => {
  type Store = typeof import("./toastStore");
  const T = Date.parse("2026-12-12T10:00:00Z");
  const fresh = async (): Promise<Store> => { vi.resetModules(); return import("./toastStore"); };
  const chatFrame = (s: Store) => s.dmArrival({ accountId: "w", fanId: 5, fromId: 5,
    msg: { id: 5700, isTip: true, price: 0, tipAmount: 10, createdAt: new Date(T).toISOString(), fromUser: { id: 5, name: "Jim" } } }, "onlyfans");
  const toastFrame = (s: Store) => s.toastArrival("w", { id: 8700, type: "tip", text: 'sent you a <a href="https://onlyfans.com/my/chats/chat/5/">$10.00 tip</a>', data: { relatedUser: { id: 5, name: "Jim" } } }, T)!;
  const pushRaw = { v: 1, tag: "w:8700", title: "Jim", body: "Tipped you $10", type: "tip", account_id: "w", href: "/messages-pro/w/5?refresh=media&fanTab=Jim" };
  type Step = "chat" | "toasts" | "push";
  const orders: Step[][] = [
    ["chat", "toasts", "push"], ["chat", "push", "toasts"], ["toasts", "chat", "push"],
    ["toasts", "push", "chat"], ["push", "chat", "toasts"], ["push", "toasts", "chat"],
  ];
  afterEach(() => { vi.restoreAllMocks(); });
  it.each(orders.map((o) => [o.join(", "), o] as const))(
    "%s → same ids and one sound key in every window", async (_l, order) => {
    vi.spyOn(Date, "now").mockReturnValue(T);
    const stores = [await fresh(), await fresh()];
    const ids: string[][] = [[], []];
    const sounds = [new Set<string>(), new Set<string>()];
    stores.forEach((s, w) => {
      for (const step of order) {
        if (step === "push") {
          if (w === 0) s.deliverPushNotice(pushRaw, () => ({ ...DEFAULT_NOTIF_SETTINGS, enabled: true }), () => true);
          continue;
        }
        const a = s.oneTip(step === "chat" ? chatFrame(s) : toastFrame(s), T);
        ids[w].push(a.id);
        if (s.claimUnseen("w#sound", a.id)) sounds[w].add(`w:${a.id}`);
      }
    });
    expect(ids[0]).toEqual(ids[1]);
    expect([...sounds[0]]).toEqual([...sounds[1]]);
    expect(sounds[0].size).toBe(1);
  });

  it.each([["push first", true], ["stream first", false]])(
    "a timed chat-tip push (%s) only reads: both windows ring under one key", async (_l, pushFirst) => {
    const at = T - 2 * 60_000;
    vi.spyOn(Date, "now").mockReturnValue(T + 4 * 60_000);
    const raw = { ...pushRaw, tag: "w:m5700", at };
    const stores = [await fresh(), await fresh()];
    const sounds = [new Set<string>(), new Set<string>()];
    stores.forEach((s, w) => {
      const ring = (a: { id: string }) => { if (s.claimUnseen("w#sound", a.id)) sounds[w].add(`w:${a.id}`); };
      const push = () => {
        if (w !== 0) return;
        s.deliverPushNotice(raw, () => ({ ...DEFAULT_NOTIF_SETTINGS, enabled: true }), () => true, (a) => {
          const sale = s.pushedCard(a);
          if (sale) ring(sale);
          return true;
        });
      };
      if (pushFirst) push();
      ring(s.oneTip(chatFrame(s), T));
      if (!pushFirst) push();
      ring(s.oneTip(toastFrame(s), T + 4 * 60_000));
    });
    expect([...sounds[0]]).toEqual([...sounds[1]]);
    expect([...sounds[0]]).toEqual(["w:m5700"]);
  });
});
