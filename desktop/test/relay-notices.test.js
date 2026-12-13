"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const { DEFAULT_SETTINGS, parseSettings, shouldPing, noticesFor, freshDm, relayClock, SeenKeys, createNotifSettingsCache } = require("../lib/relay-notices");

const path = require("node:path");
const fs = require("node:fs");

const FIXTURE = path.join(__dirname, "..", "..", "service", "tests", "fixtures", "notice_cases.json");
const { cases } = JSON.parse(fs.readFileSync(FIXTURE, "utf8"));

const frameType = (frame) => Object.keys(frame).find((k) => !k.startsWith("__"));

test("notice_cases.json: the page's notices, gated by the same settings", () => {
  assert.ok(cases.length >= 15);
  for (const c of cases) {
    const settings = parseSettings(JSON.stringify(c.settings || {}));
    const got = noticesFor(frameType(c.frame), c.frame).filter((n) => shouldPing(settings, n.typeKey));
    assert.deepEqual(got, c.expect, c.name);
  }
});

test("a tip DM is a tip notice with its amount; the title falls back to the brand passed in", () => {
  const env = { __account_id: "100", api2_chat_message: { id: 9, isTip: true, tipAmount: 12, price: 0, fromUser: { id: 5 } } };
  assert.deepEqual(noticesFor("api2_chat_message", env, "Example App"), [{
    id: "100:m9",
    typeKey: "tip",
    title: "Example App",
    body: "Tipped you $12",
    href: "/messages-pro/100/5?refresh=media&fanTab=fan+5",
  }]);
  const free = { ...env, api2_chat_message: { ...env.api2_chat_message, tipAmount: 0 } };
  assert.equal(noticesFor("api2_chat_message", free)[0].body, "Sent you a tip");
});

test("events without an account or of other types are ignored", () => {
  assert.deepEqual(noticesFor("api2_chat_message", { api2_chat_message: { id: 1, fromUser: { id: 2 } } }), []);
  assert.deepEqual(noticesFor("ping", { __account_id: "1" }), []);
  assert.deepEqual(noticesFor("resync", {}), []);
});

test("settings: the app's stored JSON over the defaults; the gate", () => {
  assert.equal(parseSettings(null), DEFAULT_SETTINGS);
  assert.equal(parseSettings("{bad json"), DEFAULT_SETTINGS);
  const s = parseSettings(JSON.stringify({ toast: { message: true }, osPing: true }));
  assert.equal(s.toast.message, true);
  assert.equal(s.toast.tip, true);
  assert.equal(shouldPing(s, "message"), true);
  assert.equal(shouldPing(DEFAULT_SETTINGS, "message"), false);
  assert.equal(shouldPing(DEFAULT_SETTINGS, "purchases"), true);
  assert.equal(shouldPing({ ...s, enabled: false }, "message"), false);
  assert.equal(shouldPing({ ...s, osPing: false }, "message"), false);
  assert.equal(shouldPing(s, null), false);
});

test("seen keys dedupe and stay bounded", () => {
  const seen = new SeenKeys(2);
  assert.equal(seen.claim("a"), true);
  assert.equal(seen.claim("a"), false);
  seen.claim("b");
  seen.claim("c");
  assert.equal(seen.claim("a"), true);
});

test("freshDm: DM alerts and badge only within 5 min of the source time; missing = stale", () => {
  const now = Date.parse("2026-12-09T12:00:00Z");
  const dm = (createdAt) => ({ __account_id: 1, api2_chat_message: { id: 1, createdAt } });
  const rows = [
    ["zoned now", dm("2026-12-09T12:00:00Z"), true],
    ["zone-less UTC 4 min old", dm("2026-12-09 11:56:00.123456"), true],
    ["offset zone 4 min old", dm("2026-12-09T13:56:00+02:00"), true],
    ["6 min old", dm("2026-12-09T11:54:00Z"), false],
    ["years old", dm("2021-03-01T10:00:00Z"), false],
    ["6 min ahead", dm("2026-12-09T12:06:00Z"), false],
    ["missing", dm(undefined), false],
    ["blank", dm("  "), false],
    ["garbage", dm("not a date"), false],
    ["epoch ms 1 min old", dm(now - 60_000), true],
    ["epoch ms 6 min old", dm(now - 6 * 60_000), false],
    ["epoch seconds", dm(now / 1000), false],
    ["no message", { __account_id: 1 }, false],
  ];
  for (const [name, env, want] of rows) assert.equal(freshDm("api2_chat_message", env, now), want, name);
  assert.equal(freshDm("purchase_notified", { purchase_notified: {} }, now), true, "purchases are never aged out");
  assert.equal(freshDm("toasts", { toasts: [] }, now), true);
});

test("relayClock: a skewed PC clock still alerts a fresh DM once a ping set the Relay offset", () => {
  const relay = Date.parse("2026-12-09T12:00:00Z");
  const dm = (createdAt) => ({ __account_id: 1, api2_chat_message: { id: 1, createdAt } });
  for (const skew of [3 * 3600_000, -3 * 3600_000]) {
    let local = relay + skew;
    const clock = relayClock(() => local);
    assert.equal(clock.now(), local, "no ping yet = local clock");
    clock.see("ping", { ts: "x" });
    clock.see("api2_chat_message", { ts: relay / 1000 });
    assert.equal(clock.now(), local, "only a numeric ping ts sets the offset");
    clock.see("ping", { ts: relay / 1000 });
    assert.equal(freshDm("api2_chat_message", dm("2026-12-09T11:59:00Z"), clock.now()), true, `skew ${skew}`);
    assert.equal(freshDm("api2_chat_message", dm("2026-12-09T11:50:00Z"), clock.now()), false, `skew ${skew}`);
    local += 60_000;
    assert.equal(clock.now(), relay + 60_000);
  }
});

const ON = { settings: JSON.stringify({ enabled: true, osPing: true }), brand: "Acme" };
const MUTED = { settings: JSON.stringify({ enabled: true, osPing: false }), brand: "Acme" };

function deferred() {
  let resolve, reject;
  const promise = new Promise((res, rej) => ((resolve = res), (reject = rej)));
  return { promise, resolve, reject };
}

function pageReads(...outcomes) {
  const calls = [];
  const read = () => {
    const d = deferred();
    calls.push(d);
    const next = outcomes.shift();
    if (next instanceof Error) d.reject(next);
    else if (next !== undefined) d.resolve(next);
    return d.promise;
  };
  return { read, calls };
}

test("a burst of live notices reads the page's notification settings once per TTL, again after a page load", async () => {
  let t = 1_000;
  const page = pageReads(ON, ON, ON);
  const cache = createNotifSettingsCache({ ttlMs: 30_000, read: page.read, now: () => t });
  await Promise.all(Array.from({ length: 50 }, () => cache.refresh()));
  assert.equal(page.calls.length, 1);
  t += 29_999;
  await cache.refresh();
  assert.equal(page.calls.length, 1);
  t += 1;
  await cache.refresh();
  assert.equal(page.calls.length, 2);
  cache.stale();
  await cache.refresh();
  await cache.refresh();
  assert.equal(page.calls.length, 3);
});

test("muting OS alerts, a live notice inside the TTL, then a reload: the next notice pings nothing", async () => {
  let t = 1_000;
  const run = async (pageSignalsChange) => {
    const cache = createNotifSettingsCache({ ttlMs: 30_000, read: pageReads(ON, MUTED).read, now: () => t });
    await cache.refresh();
    t += 1_000;
    if (pageSignalsChange) cache.push(MUTED.settings);
    t += 1_000;
    await cache.refresh();
    return shouldPing(cache.current(), "tip") ? 1 : 0;
  };
  assert.equal(shouldPing(parseSettings(ON.settings), "tip"), true);
  assert.equal(await run(false), 1, "without the page's change signal the TTL keeps the stale unmuted settings");
  assert.equal(await run(true), 0);
});

test("a read already in flight when the page mutes never brings the old unmuted settings back", async () => {
  const page = pageReads();
  const cache = createNotifSettingsCache({ ttlMs: 30_000, read: page.read });
  const reading = cache.refresh();
  await Promise.resolve();
  cache.push(MUTED.settings);
  page.calls[0].resolve(ON);
  await reading;
  assert.equal(shouldPing(cache.current(), "tip"), false);
  await cache.refresh();
  assert.equal(page.calls.length, 1, "the pushed value counts as fresh");
});

test("a page load during a read discards that read and starts a fresh one", async () => {
  const page = pageReads();
  const cache = createNotifSettingsCache({ ttlMs: 30_000, read: page.read });
  const old = cache.refresh();
  await Promise.resolve();
  cache.stale();
  const fresh = cache.refresh();
  await Promise.resolve();
  assert.equal(page.calls.length, 2);
  page.calls[1].resolve(MUTED);
  page.calls[0].resolve(ON);
  await Promise.all([old, fresh]);
  assert.equal(cache.current().osPing, false);
});

test("a failed first read keeps the TTL open so the next notice retries; overlapping notices share one read", async () => {
  let t = 1_000;
  const page = pageReads(new Error("timeout"));
  const cache = createNotifSettingsCache({ ttlMs: 30_000, read: page.read, now: () => t });
  await cache.refresh();
  assert.deepEqual(cache.current(), DEFAULT_SETTINGS);
  t += 2_000;
  const a = cache.refresh();
  const b = cache.refresh();
  await Promise.resolve();
  assert.equal(page.calls.length, 2, "retried, and the two overlapping notices coalesced");
  page.calls[1].resolve(MUTED);
  await Promise.all([a, b]);
  assert.equal(cache.current().osPing, false);
  t += 1_000;
  await cache.refresh();
  assert.equal(page.calls.length, 2, "a successful read starts the TTL");
});

test("a page whose storage read fails keeps the last settings and retries; only an accepted read updates the brand", async () => {
  let t = 1_000;
  const brands = [];
  const page = pageReads(MUTED, new Error("SecurityError: localStorage"), { settings: 42 }, { settings: null, brand: "Other" });
  const cache = createNotifSettingsCache({ ttlMs: 30_000, read: page.read, onFresh: (v) => brands.push(v.brand), now: () => t });
  await cache.refresh();
  t += 31_000;
  await cache.refresh();
  await cache.refresh();
  assert.equal(cache.current().osPing, false, "a failed or malformed read never unmutes");
  assert.equal(page.calls.length, 3, "each failure leaves the next notice due");
  await cache.refresh();
  assert.deepEqual(cache.current(), DEFAULT_SETTINGS, "a page with no saved settings is read as the defaults");
  assert.deepEqual(brands, ["Acme", "Other"]);

  const raced = pageReads();
  const superseded = [];
  const c2 = createNotifSettingsCache({ ttlMs: 30_000, read: raced.read, onFresh: (v) => superseded.push(v.brand) });
  const reading = c2.refresh();
  await Promise.resolve();
  c2.stale();
  raced.calls[0].resolve(ON);
  await reading;
  assert.deepEqual(superseded, [], "a superseded read never touches the brand");
});
