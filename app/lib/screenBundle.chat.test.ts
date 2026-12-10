import { cleanup, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  attributionSince, classify, outcome, prefetchScreen, resetScreenBundles, screenJoin, screenRead, useScreen, type Read,
} from "./screenBundle";
import { bundlePath, screenKey, type Screen } from "./screenKey";

const CHAT: Screen = { kind: "chat", accountId: "A1", fanId: "42", lacks: ["savedReplies"] };
const CK = "chat|A1|42|savedReplies";
const FIELDS = {
  seed: { messages: [{ id: 9 }] }, fan: { fan_id: 42 }, attribution: { by_msg_id: { 5: { e: 1 }, 9: { e: 2 } } },
  fanHistory: { by_media: {} }, scheduledSends: { list: [] }, savedReplies: { list: [] },
};
const answer = (read: string, body: unknown) => ({ accountId: read === "scheduledSends" ? "A1" : null, read, body });
const BODY = { answers: Object.entries(FIELDS).map(([k, v]) => answer(k, v)), thumbs: [], asOf: 1 };
const without = (read: string) => BODY.answers.filter((a) => a.read !== read);

afterEach(() => { cleanup(); resetScreenBundles(); });

describe("chat classify", () => {
  it.each<[string, string, string | null, Partial<Read> | null]>([
    ["seed page", "/admin/messages/A1/42?limit=30", null, { field: "seed", bundle: CHAT, starter: false }],
    ["an older seed page", "/admin/messages/A1/42?limit=30&before_id=9", null, null],
    ["another limit", "/admin/messages/A1/42?limit=50", null, null],
    ["another fan's seed", "/admin/messages/A1/43?limit=30", null, null],
    ["attribution bare", "/admin/messages/A1/42/attribution", null, { field: "attribution" }],
    ["attribution since", "/admin/messages/A1/42/attribution?since_id=5", null, { field: "attribution", since: 5 }],
    ["attribution bad since", "/admin/messages/A1/42/attribution?since_id=x", null, null],
    ["attribution since past 2^53 (a rounded snowflake)", "/admin/messages/A1/42/attribution?since_id=731234567890123500000", null, null],
    ["fan", "/admin/fans/A1/42", null, { field: "fan" }],
    ["fan-history", "/admin/vault/fan-history?account_id=A1&fan_id=42", null, { field: "fanHistory" }],
    ["scheduled sends, the Creator's", "/api/of/v2/scheduled-sends?fan_id=42", "A1", { field: "scheduledSends", accountId: "A1" }],
    ["scheduled sends, unscoped", "/api/of/v2/scheduled-sends?fan_id=42", null, null],
    ["scheduled sends, another Creator", "/api/of/v2/scheduled-sends?fan_id=42", "B", null],
    ["saved replies lacked", "/admin/saved-replies?account_id=A1", null, { field: "savedReplies", once: true }],
    ["sensitive words not lacked", "/admin/sensitive-words?account_id=A1", null, null],
    ["settings not lacked", "/admin/settings/applied", "A1", null],
    ["a Creator-scoped admin read", "/admin/fans/A1/42", "A1", null],
    ["a share token", "/admin/fans/A1/42?t=x", null, null],
  ])("%s", (_n, url, aid, want) => {
    const r = classify(url, aid, CHAT);
    if (want == null) expect(r).toBeNull();
    else expect(r).toMatchObject(want);
  });

  it("key and path", () => {
    expect(screenKey(CHAT)).toBe(CK);
    expect(bundlePath(CHAT)).toBe("/admin/screens/chat?account=A1&fan=42&lacks=savedReplies");
    expect(bundlePath({ ...CHAT, lacks: [] })).toBe("/admin/screens/chat?account=A1&fan=42");
  });
});

describe("chat outcome", () => {
  const read = (field: Read["field"], extra: Partial<Read> = {}): Read =>
    ({ field, accountId: null, starter: false, bundle: CHAT, ...extra });
  it("each field is its route's body", () => {
    expect(outcome(BODY, read("seed"))).toEqual({ kind: "body", body: FIELDS.seed });
    expect(outcome(BODY, read("scheduledSends", { accountId: "A1" }))).toEqual({ kind: "body", body: FIELDS.scheduledSends });
    expect(outcome(BODY, read("scheduledSends"))).toEqual({ kind: "miss" });
    expect(outcome(BODY, read("sensitiveWords"))).toEqual({ kind: "miss" });
  });
  it("attribution since: derived from the bare rows", () => {
    expect(outcome(BODY, read("attribution", { since: 6 }))).toEqual({ kind: "body", body: { by_msg_id: { 9: { e: 2 } } } });
  });
  it("an error is the route's; a late read is a miss (no follow-up)", async () => {
    const err = { answers: [...without("fan"), { accountId: null, read: "fan", status: 404, detail: "nope" }] };
    expect(outcome(err, read("fan"))).toEqual({ kind: "error", status: 404, detail: "nope" });
    renderHook(() => useScreen(CHAT));
    const late = { answers: [...without("seed"), { accountId: null, read: "seed", status: 504, detail: { upstream_status: "bundle_deadline" } }] };
    const get = vi.fn(async () => late);
    prefetchScreen(CHAT, get);
    expect(await screenJoin(screenRead("/admin/messages/A1/42?limit=30", null)!, get)).toEqual({ kind: "miss" });
    expect(get).toHaveBeenCalledTimes(1);
  });
  it("settings: only when lacked, Creator-scoped, and answered once per bundle", async () => {
    const S: Screen = { ...CHAT, lacks: ["settings"] };
    expect(classify("/admin/settings/applied", "A1", S)).toMatchObject({ field: "settings", accountId: "A1", once: true });
    expect(classify("/admin/settings/applied", null, S)).toBeNull();
    renderHook(() => useScreen(S));
    const settings = { flags: {} };
    const get = vi.fn(async () => ({ answers: [{ accountId: "A1", read: "settings", body: settings }] }));
    prefetchScreen(S, get);
    expect(await screenJoin(screenRead("/admin/settings/applied", "A1")!, get)).toEqual({ kind: "body", body: settings });
    expect(await screenJoin(screenRead("/admin/settings/applied", "A1")!, get)).toEqual({ kind: "miss" });
  });
  it("a once read is served once then misses; other reads join repeatedly", async () => {
    expect(classify("/admin/fans/A1/42", null, CHAT)).not.toHaveProperty("once");
    renderHook(() => useScreen(CHAT));
    const get = vi.fn(async () => BODY);
    prefetchScreen(CHAT, get);
    const saved = () => screenJoin(screenRead("/admin/saved-replies?account_id=A1", null)!, get);
    const fan = () => screenJoin(screenRead("/admin/fans/A1/42", null)!, get);
    expect(await saved()).toEqual({ kind: "body", body: FIELDS.savedReplies });
    expect(await saved()).toEqual({ kind: "miss" });
    expect(await fan()).toEqual({ kind: "body", body: FIELDS.fan });
    expect(await fan()).toEqual({ kind: "body", body: FIELDS.fan });
    expect(get).toHaveBeenCalledTimes(1);
  });
});

describe("attributionSince", () => {
  const rows = (n: number) => ({ by_msg_id: Object.fromEntries(Array.from({ length: n }, (_, i) => [String(i + 1), {}])) });
  it.each<[string, unknown, number, unknown]>([
    ["rows at or past since", { by_msg_id: { 3: 1, 5: 2, 7: 3 } }, 5, { by_msg_id: { 5: 2, 7: 3 } }],
    ["text ids compared as BigInt", { by_msg_id: { "9007199254740993": 1, "9007199254740990": 2 } },
      9007199254740991, { by_msg_id: { "9007199254740993": 1 } }],
    ["at the limit: the route answers", rows(200), 1, null],
    ["under the limit", rows(199), 199, { by_msg_id: { 199: {} } }],
    ["no body", null, 1, null],
  ])("%s", (_n, bare, since, want) => {
    expect(attributionSince(bare, since)).toEqual(want);
  });
});
