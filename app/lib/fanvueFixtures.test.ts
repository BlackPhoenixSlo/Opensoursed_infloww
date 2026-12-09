import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { fanIdFromParam } from "@/lib/fanId";
import { FIXTURE_ACCOUNT, FIXTURE_ACCOUNT_ID, fixtureFanvueReads } from "@/lib/fanvueFixtures";
import { readFailure, type FanvueReads, type ReadName, type ReadResp } from "@/lib/fanvueReads";
import { RelayError } from "@/lib/relay";

const FAN_1 = 700000000000001;

type Entry = { call: (r: FanvueReads) => Promise<unknown>; rows: (r: FanvueReads) => Promise<unknown[]> };
const entry = <T,>(call: (r: FanvueReads) => Promise<T>, of: (b: T) => unknown[]): Entry => ({ call, rows: async (r) => of(await call(r)) });

const READS: Record<ReadName, Entry> = {
  me: entry((r) => r.me(), (b) => Object.keys(b)),
  chats: entry((r) => r.chats(), (b) => b.list ?? []),
  chat: entry((r) => r.chat(FAN_1), (b) => (b.lastMessage ? [b.lastMessage] : [])),
  folders: entry((r) => r.folders(), (b) => b.list),
  messages: entry((r) => r.messages(FAN_1), (b) => b.list),
  chatMedia: entry((r) => r.chatMedia(FAN_1), (b) => b.list),
  vaultLists: entry((r) => r.vaultLists(), (b) => b.list),
  vaultMedia: entry((r) => r.vaultMedia(), (b) => b.list),
  lists: entry((r) => r.lists(), (b) => b.list),
  listUsers: entry((r) => r.listUsers("700000000300001"), (b) => b),
  schedules: entry((r) => r.schedules(), (b) => b.list),
  massMessages: entry((r) => r.massMessages(), (b) => b.list),
  notifications: entry((r) => r.notifications(), (b) => b.list),
  notificationCount: entry((r) => r.notificationCount(), (b) => Object.values(b).filter(Boolean)),
  revenue: entry((r) => r.revenue({ from: "2026-11-01", to: "2026-11-30" }), (b) => b.rows),
  payoutStats: entry((r) => r.payoutStats(), (b) => Object.keys(b.list.months ?? {})),
  earningsChart: entry((r) => r.earningsChart(), (b) => Object.keys(b)),
  topSpenders: entry((r) => r.topSpenders(), (b) => b.users),
  subscribersChart: entry((r) => r.subscribersChart(), (b) => b.subscribes ?? []),
  trackingLinks: entry((r) => r.trackingLinks(), (b) => b.links),
  fanRetention: entry((r) => r.fanRetention(), (b) => b.snapshots),
  spending: entry((r) => r.spending(), (b) => b.list),
  ingestHealth: entry((r) => r.ingestHealth(), (b) => b.accounts),
};
const NAMES = Object.keys(READS) as ReadName[];

let fetchMock: ReturnType<typeof vi.fn>;
beforeEach(() => {
  fetchMock = vi.fn();
  vi.stubGlobal("fetch", fetchMock);
});
afterEach(() => {
  expect(fetchMock).not.toHaveBeenCalled();
  vi.unstubAllGlobals();
});

const failure = (p: Promise<unknown>) => p.then(() => { throw new Error("resolved"); }, (e: unknown) => e);

describe("fixtureFanvueReads states", () => {
  it.each(NAMES)("%s: data has rows, empty keeps the shape with none", async (name) => {
    const { rows } = READS[name];
    expect((await rows(fixtureFanvueReads())).length).toBeGreaterThan(0);
    expect(await rows(fixtureFanvueReads({ [name]: "empty" }))).toEqual([]);
  });

  it.each(NAMES)("%s: loading never settles", async (name) => {
    const pending = Symbol("pending");
    const raced = await Promise.race([READS[name].call(fixtureFanvueReads({ [name]: "loading" })), new Promise((r) => setTimeout(() => r(pending), 20))]);
    expect(raced).toBe(pending);
  });

  it.each(NAMES)("%s: error, lacks and relink reject with RelayErrors readFailure sorts", async (name) => {
    const { call } = READS[name];
    const err = await failure(call(fixtureFanvueReads({ [name]: "error" })));
    expect(err).toBeInstanceOf(RelayError);
    expect((err as RelayError).status).toBe(503);
    expect(readFailure(err)).toEqual({ kind: "error" });

    const lacks = await failure(call(fixtureFanvueReads({ [name]: { lacks: "pin_message" } })));
    expect(lacks).toBeInstanceOf(RelayError);
    expect((lacks as RelayError).status).toBe(501);
    expect(readFailure(lacks)).toEqual({ kind: "lacks", reason: "platform_lacks:pin_message" });

    const relink = await failure(call(fixtureFanvueReads({ [name]: "relink" })));
    expect(relink).toBeInstanceOf(RelayError);
    expect((relink as RelayError).status).toBe(502);
    expect(readFailure(relink)).toEqual({ kind: "relink" });
  });

  it("an override touches only its read", async () => {
    const reads = fixtureFanvueReads({ chats: "error", vaultMedia: "empty" });
    expect((await reads.messages(FAN_1)).list.length).toBeGreaterThan(0);
    expect((await reads.vaultLists()).list.length).toBeGreaterThan(0);
  });
});

const UUID = /[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/i;
const ID_KEY = /^id$|Id$|_id$|Ids$|^userLists$/;
const ALIAS_LO = 700_000_000_000_000;
const ALIAS_HI = 700_999_999_999_999;
const MSG_LO = Date.parse("2026-11-01T00:00:00.000Z");
const MSG_HI = Date.parse("2026-12-01T00:00:00.000Z");
const MSG_MARK = 777;
const MSG_READS: readonly ReadName[] = ["messages", "chats", "chat", "chatMedia"];
const fixtureMessage = (n: number) => n % 1000 === MSG_MARK && Math.floor(n / 1000) >= MSG_LO && Math.floor(n / 1000) < MSG_HI;
const synthetic = (n: number, read?: ReadName) =>
  (n >= ALIAS_LO && n <= ALIAS_HI) || (read !== undefined && MSG_READS.includes(read) && fixtureMessage(n));
const CAPTURE_TS = /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$/;

const FIXTURE_HANDLE = "serenaholt";
const FAN_NAME = /^[A-Z][a-z]+ [A-Z]\.$/;
const FAN_HANDLE = /^[a-z]+[a-z0-9_]*$/;

function* people(v: unknown): Generator<Record<string, unknown>> {
  if (Array.isArray(v)) for (const x of v) yield* people(x);
  else if (v && typeof v === "object") {
    const o = v as Record<string, unknown>;
    if ("username" in o || ("name" in o && "avatar" in o)) yield o;
    for (const x of Object.values(o)) yield* people(x);
  }
}

function* walk(v: unknown, key = ""): Generator<[string, unknown]> {
  if (Array.isArray(v)) for (const x of v) yield* walk(x, key);
  else if (v && typeof v === "object") for (const [k, x] of Object.entries(v)) yield* walk(x, k);
  else yield [key, v];
}

const idValues = async (name: ReadName) =>
  [...walk(await READS[name].call(fixtureFanvueReads()))].filter(([k, v]) => ID_KEY.test(k) && v !== null && v !== FIXTURE_ACCOUNT_ID);

describe("fixture identities are synthetic", () => {
  it("the subscriber chart and earnings series carry no total or delta, as the Relay sends them", async () => {
    const b = await fixtureFanvueReads().subscribersChart();
    expect(b.total).toBeNull();
    expect(b.delta).toBeNull();
    for (const s of Object.values(await fixtureFanvueReads().earningsChart())) expect(s?.delta).toBeNull();
  });

  it("the creator id is the fixture account id", async () => {
    expect((await fixtureFanvueReads().me()).id).toBe(FIXTURE_ACCOUNT_ID);
  });

  it.each(NAMES)("%s: names, ids, urls and strings carry no real identity", async (name) => {
    for (const person of people(await READS[name].call(fixtureFanvueReads()))) {
      const { name: shown, username } = person as { name?: string; username?: string };
      if (person.id === FIXTURE_ACCOUNT_ID || username === FIXTURE_HANDLE) {
        expect(username).toBe(FIXTURE_HANDLE);
        if (shown !== undefined) expect(shown).toBe(FIXTURE_ACCOUNT.nickname);
      } else {
        if (shown !== undefined) expect(shown).toMatch(FAN_NAME);
        if (username !== undefined) expect(username).toMatch(FAN_HANDLE);
        if (shown !== undefined && username !== undefined) expect(username.startsWith(shown.split(" ")[0].toLowerCase())).toBe(true);
      }
    }
    for (const [key, v] of walk(await READS[name].call(fixtureFanvueReads()))) {
      if (ID_KEY.test(key) && v !== null && v !== FIXTURE_ACCOUNT_ID) {
        expect(synthetic(Number(v), name), `${name}.${key}=${String(v)}`).toBe(true);
      }
      if (typeof v !== "string") continue;
      if (UUID.test(v)) expect(v).toBe(FIXTURE_ACCOUNT_ID);
      expect(v).not.toContain("@");
      expect(v.toLowerCase()).not.toContain("fanvue.com");
      if (/^https?:/.test(v)) expect(new URL(v).hostname).toMatch(/\.(example|invalid)$/);
    }
  });

  it.each([
    ["a 10-digit OF-style id", 7000000001, false],
    ["a 15-digit synthetic alias", 700000000000001, true],
    ["a 15-digit alias outside the synthetic band", 123456789012345, false],
    ["a fixture message alias: fixture window and marker", Date.parse("2026-11-30T19:29:51.723Z") * 1000 + 777, true],
    ["a real-looking 2026 message alias without the marker", Date.parse("2026-11-30T19:29:51.723Z") * 1000 + 1, false],
    ["a real-looking first message alias at k=0", Date.parse("2026-11-12T08:00:00.000Z") * 1000, false],
    ["a marked alias outside the fixture window", Date.parse("2026-06-01T00:00:00.000Z") * 1000 + 777, false],
    ["a marked alias from 2030", Date.parse("2030-01-01T00:00:00.000Z") * 1000 + 777, false],
  ])("the guard's id bands: %s", (_k, n, ok) => {
    expect(synthetic(n, "messages")).toBe(ok);
  });

  it("a fixture message alias passes only on reads that carry messages", () => {
    const n = Date.parse("2026-11-30T19:29:51.723Z") * 1000 + 777;
    expect(synthetic(n, "chatMedia")).toBe(true);
    expect(synthetic(n, "listUsers")).toBe(false);
    expect(synthetic(n)).toBe(false);
  });

  it("the guard lets nothing non-numeric through", () => {
    expect(synthetic(Number("subscribers"))).toBe(false);
  });
});

describe("fixtures follow the Relay capture", () => {
  it.each(NAMES)("%s: every id is a 15-16 digit alias that survives JSON and the URL param round trip", async (name) => {
    for (const [key, v] of await idValues(name)) {
      const n = Number(v);
      expect(Number.isSafeInteger(n), `${name}.${key}=${String(v)}`).toBe(true);
      expect(String(n).length, `${name}.${key}=${String(v)}`).toBeGreaterThanOrEqual(15);
      expect(String(n).length).toBeLessThanOrEqual(16);
      expect(JSON.parse(JSON.stringify(v))).toBe(v);
      expect(fanIdFromParam(String(v))).toBe(n);
    }
  });

  it("mass message ids are all strings, as the queue type declares", async () => {
    const { list } = await fixtureFanvueReads().massMessages();
    expect(list.length).toBeGreaterThan(0);
    for (const m of list) expect(typeof m.id).toBe("string");
  });

  it("message aliases carry their send time in milliseconds", async () => {
    const reads = fixtureFanvueReads();
    const msgs = [...(await reads.messages(FAN_1)).list, ...(await reads.chats()).list.flatMap((c) => (c.lastMessage ? [c.lastMessage] : []))];
    expect(msgs.length).toBeGreaterThan(0);
    for (const m of msgs) expect(Math.floor(Number(m.id) / 1000), String(m.id)).toBe(Date.parse(m.createdAt!));
  });

  it.each(NAMES)("%s: every timestamp is the captured ISO form with milliseconds and Z", async (name) => {
    for (const [key, v] of walk(await READS[name].call(fixtureFanvueReads()))) {
      if (typeof v === "string" && /^\d{4}-\d\d-\d\dT/.test(v)) expect(v, `${name}.${key}`).toMatch(CAPTURE_TS);
    }
  });

  it.each([
    ["Z with milliseconds", "2026-11-30T19:29:51.723Z"],
    ["+00:00 with milliseconds", "2026-11-30T19:29:51.723+00:00"],
  ])("both timestamp forms parse to the same instant: %s", (_k, iso) => {
    expect(Date.parse(iso)).toBe(Date.UTC(2026, 10, 30, 19, 29, 51, 723));
  });

  it.each(["lists", "vaultLists"] as const)("%s: every row id is a 15-16 digit integer alias, whatever the list's type", async (name) => {
    const { list } = await fixtureFanvueReads()[name]();
    expect(list.length).toBeGreaterThan(0);
    for (const l of list) {
      expect(typeof l.id, String(l.id)).toBe("number");
      expect(String(l.id), String(l.id)).toMatch(/^\d{15,16}$/);
      expect(Number.isSafeInteger(l.id)).toBe(true);
    }
  });

  it("list rows are custom or smart; smart rows are read-only and readable like custom ones", async () => {
    const reads = fixtureFanvueReads();
    const { list } = await reads.lists();
    for (const l of list) expect(["custom", "smart"], String(l.id)).toContain(l.type);
    const smart = list.filter((l) => l.type === "smart");
    expect(smart.length).toBeGreaterThan(0);
    expect(list.some((l) => l.type === "custom")).toBe(true);
    for (const l of smart) expect([l.canUpdate, l.canDelete, l.canAddUsers, l.canManageUsers]).toEqual([false, false, false, false]);
    for (const l of list) {
      expect((await reads.listUsers(l.id)).length, String(l.id)).toBeGreaterThan(0);
      expect((await reads.listUsers(String(l.id))).length, String(l.id)).toBeGreaterThan(0);
    }
  });

  it("a dynamic list is refused only through the override, with the Relay's Lacks reason", async () => {
    const err = await failure(fixtureFanvueReads({ listUsers: { lacks: "dynamic_lists" } }).listUsers(700000000300009));
    expect(err).toBeInstanceOf(RelayError);
    expect((err as RelayError).status).toBe(501);
    expect(readFailure(err)).toEqual({ kind: "lacks", reason: "platform_lacks:dynamic_lists" });
    expect((await fixtureFanvueReads().listUsers(700000000300009)).length).toBeGreaterThan(0);
  });

  it("notifications carry only events the Fanvue event map has, each with a numeric alias", async () => {
    const { list } = await fixtureFanvueReads().notifications();
    expect(list.length).toBeGreaterThan(0);
    for (const n of list) {
      expect(["commented", "favorited", "purchases", "subscribed", "tip"]).toContain(n.type);
      expect(typeof n.id).toBe("number");
    }
  });

  it("vault and chat media preview and full are the one main rendition", async () => {
    const reads = fixtureFanvueReads();
    const items = [
      ...(await reads.vaultMedia()).list,
      ...(await reads.chatMedia(FAN_1)).list.flatMap((m) => m.media ?? []),
      ...(await reads.massMessages()).list.flatMap((m) => m.media ?? []),
    ];
    expect(items.length).toBeGreaterThan(0);
    for (const m of items) expect(m.files?.preview, String(m.id)).toEqual(m.files?.full);
  });

  it("chat media joins the thread's messages by id", async () => {
    const reads = fixtureFanvueReads();
    const thread = new Set((await reads.messages(FAN_1)).list.map((m) => m.id));
    const joined = (await reads.chatMedia(FAN_1)).list.filter((m) => thread.has(m.id));
    expect(joined.length).toBeGreaterThan(0);
  });

  it("message ids are numbers and senders carry only id and handle", async () => {
    for (const m of (await fixtureFanvueReads().messages(FAN_1)).list) {
      expect(typeof m.id).toBe("number");
      expect(Object.keys(m.fromUser).sort()).toEqual(["id", "username"]);
    }
  });

  it("tracking links name the platform they come from", async () => {
    for (const l of (await fixtureFanvueReads().trackingLinks()).links) expect(l.source).toBe("fanvue");
  });

  const gap = <N extends ReadName>(name: N, of: (b: ReadResp<N>) => object[], keys: string[]) =>
    ({ name, of: of as (b: unknown) => object[], keys });
  const GAPS = [
    gap("me", (b) => [b], ["canEarn", "tipsEnabled", "location", "website", "isVerified", "isVisibleOnline"]),
    gap("chats", (b) => b.list, ["canSendMessage", "canNotSendReason"]),
    gap("chat", (b) => [b], ["canSendMessage", "canNotSendReason"]),
    gap("chats", (b) => b.list.flatMap((c) => (c.lastMessage ? [c.lastMessage] : [])), ["isFree", "price", "isTip", "lockedText", "isOpened"]),
    gap("messages", (b) => b.list, ["media", "mediaCount", "price", "isFree", "isTip", "lockedText", "isOpened"]),
    gap("messages", (b) => b.list.map((m) => m.fromUser), ["name", "avatar"]),
    gap("chatMedia", (b) => b.list, ["text", "isFromQueue", "mediaCount"]),
    gap("vaultLists", (b) => [b, ...b.list], ["all", "photosCount", "videosCount", "gifsCount", "audiosCount", "medias"]),
    gap("listUsers", (b) => b, ["avatar"]),
    gap("massMessages", (b) => b.list, ["userIds", "lockedText"]),
    gap("schedules", (b) => b.list.flatMap((s) => [s, ...(s.entity ? [s.entity] : [])]), ["isMediaReady"]),
    gap("notifications", (b) => b.list, ["text"]),
    gap("payoutStats", (b) => Object.values(b.list.months ?? {}).flatMap((m) => (m ? [m] : [])), ["subscribes", "tips", "chat_messages"]),
    gap("topSpenders", (b) => b.users.map((u) => u.subscribedOnData ?? {}), ["streamsSumm"]),
    gap("subscribersChart", (b) => [b], ["earnings"]),
    gap("topSpenders", (b) => b.users.map((u) => u.subscribedOnData ?? {}), ["subscribesSumm", "tipsSumm", "messagesSumm", "postsSumm"]),
    gap("trackingLinks", (b) => b.links, ["code", "url_verified", "end_date", "is_deleted", "fans_who_spent", "tags", "earnings_cents"]),
    gap("spending", (b) => b.list, ["messageUuid"]),
  ];
  it.each(GAPS)("$name carries none of the fields the capture lacks: $keys", async ({ name, of, keys }) => {
    const objs = of(await READS[name].call(fixtureFanvueReads()));
    expect(objs.length).toBeGreaterThan(0);
    for (const o of objs) for (const k of keys) expect(Object.keys(o), `${name}.${k}`).not.toContain(k);
  });
});
