const test = require("node:test");
const assert = require("node:assert");

const { createReloadLimiter, createGraceTimer, unresponsiveGraceMs, routeToRemember, UNRESPONSIVE_GRACE_MS, WINDOW_MS } = require("../lib/recovery.js");

const ORIGIN = "https://app.example.com";

test("allows 3 reloads, then refuses until the 5-minute window slides", () => {
  let t = 1_000_000;
  const limiter = createReloadLimiter({ now: () => t });
  assert.strictEqual(limiter.tryReload(), true);
  t += 60_000;
  assert.strictEqual(limiter.tryReload(), true);
  t += 60_000;
  assert.strictEqual(limiter.tryReload(), true);
  t += 60_000;
  assert.strictEqual(limiter.tryReload(), false);
  assert.strictEqual(limiter.tryReload(), false);
  t = 1_000_000 + WINDOW_MS - 1;
  assert.strictEqual(limiter.tryReload(), false);
  t = 1_000_000 + WINDOW_MS;
  assert.strictEqual(limiter.tryReload(), true);
  assert.strictEqual(limiter.tryReload(), false);
});

test("a fresh limiter after a long quiet spell allows the full cap again", () => {
  let t = 0;
  const limiter = createReloadLimiter({ now: () => t });
  for (let i = 0; i < 3; i++) assert.strictEqual(limiter.tryReload(), true);
  assert.strictEqual(limiter.tryReload(), false);
  t += WINDOW_MS * 2;
  for (let i = 0; i < 3; i++) assert.strictEqual(limiter.tryReload(), true);
  assert.strictEqual(limiter.tryReload(), false);
});

test("remembers same-origin routes with the share token stripped", () => {
  assert.strictEqual(routeToRemember(`${ORIGIN}/messages-pro/1/2`, ORIGIN), "/messages-pro/1/2");
  assert.strictEqual(routeToRemember(`${ORIGIN}/inbox?t=secret`, ORIGIN), "/inbox");
  assert.strictEqual(routeToRemember(`${ORIGIN}/vault-pro?tab=a&t=secret#x`, ORIGIN), "/vault-pro?tab=a");
  assert.strictEqual(routeToRemember(`${ORIGIN}/`, ORIGIN), "/");
});

test("ignores anything off the app origin", () => {
  for (const url of [
    "https://onlyfans.com/my/chats",
    "http://app.example.com/inbox",
    "chrome-error://chromewebdata/",
    "about:blank",
    "file:///tmp/error.html",
    "not a url",
  ]) {
    assert.strictEqual(routeToRemember(url, ORIGIN), null, url);
  }
  assert.strictEqual(routeToRemember(`${ORIGIN}/inbox`, null), null);
});

function fakeTimers() {
  let t = 0;
  const pending = new Map();
  let next = 1;
  return {
    setTimer: (fn, ms) => (pending.set(next, { fn, at: t + ms }), next++),
    clearTimer: (id) => pending.delete(id),
    advance(ms) {
      t += ms;
      for (const [id, p] of [...pending]) if (p.at <= t) pending.delete(id), p.fn();
    },
    count: () => pending.size,
  };
}

test("unresponsive then responsive inside the grace period never reloads", () => {
  const clock = fakeTimers();
  let reloads = 0;
  const hang = createGraceTimer({ ms: 15_000, onExpire: () => reloads++, ...clock });
  hang.arm();
  clock.advance(10_000);
  hang.cancel();
  clock.advance(60_000);
  assert.strictEqual(reloads, 0);
  assert.strictEqual(hang.armed(), false);
});

test("still unresponsive when the grace period ends reloads exactly once, however often it fired", () => {
  const clock = fakeTimers();
  let reloads = 0;
  const hang = createGraceTimer({ ms: 15_000, onExpire: () => reloads++, ...clock });
  hang.arm();
  clock.advance(5_000);
  hang.arm();
  assert.strictEqual(clock.count(), 1);
  clock.advance(10_000);
  assert.strictEqual(reloads, 1);
  clock.advance(60_000);
  assert.strictEqual(reloads, 1);
  hang.arm();
  clock.advance(15_000);
  assert.strictEqual(reloads, 2);
});

test("the grace period defaults to 15 s and reads a valid env override only", () => {
  assert.strictEqual(UNRESPONSIVE_GRACE_MS, 15_000);
  assert.strictEqual(unresponsiveGraceMs({}), 15_000);
  assert.strictEqual(unresponsiveGraceMs({ OPENINFLOWW_UNRESPONSIVE_GRACE_MS: "" }), 15_000);
  assert.strictEqual(unresponsiveGraceMs({ OPENINFLOWW_UNRESPONSIVE_GRACE_MS: "abc" }), 15_000);
  assert.strictEqual(unresponsiveGraceMs({ OPENINFLOWW_UNRESPONSIVE_GRACE_MS: "-1" }), 15_000);
  assert.strictEqual(unresponsiveGraceMs({ OPENINFLOWW_UNRESPONSIVE_GRACE_MS: "300" }), 300);
});
