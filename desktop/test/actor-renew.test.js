"use strict";

const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const assert = require("node:assert/strict");
const { createRenewingFetch, captureHeaders, isActorRefusal, saveOutcome } = require("../lib/actor-renew");
const { BRAND } = require("../lib/brand");

const BASE = "https://app.example.com";

function json(status, body) {
  return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
}

function fakeFetch(script) {
  const calls = [];
  const fn = async (url, init = {}) => {
    calls.push({ url, init });
    const next = script.shift();
    if (!next) throw new Error(`unexpected fetch ${url}`);
    return typeof next === "function" ? next(url, init) : next;
  };
  return { fn, calls };
}

function fakePage(url, answer) {
  const scripts = [];
  return {
    scripts,
    wc: {
      isDestroyed: () => false,
      isCrashed: () => false,
      getURL: () => url,
      executeJavaScript: async (code) => {
        scripts.push(code);
        return typeof answer === "function" ? answer() : answer;
      },
    },
  };
}

test("expired actor with app page open: renews in the page (same-origin fetch), no main-process mint", async () => {
  const page = fakePage(`${BASE}/messages-pro/1/2`, true);
  const f = fakeFetch([json(401, { detail: { error: "actor_expired" } }), json(200, { ok: true })]);
  const send = createRenewingFetch(f.fn, () => page.wc);
  const r = await send(`${BASE}/api/of/live-window/session?t=secret`, { method: "POST", headers: { "X-Account-Id": "7" } });
  assert.equal(r.status, 200);
  assert.equal(page.scripts.length, 1);
  assert.match(page.scripts[0], /fetch\("\/auth\/actor", \{ method: "POST", credentials: "same-origin"/);
  assert.doesNotMatch(page.scripts[0], /secret/);
  const seen = [];
  const run = new Function("fetch", `return ${page.scripts[0]}`);
  assert.equal(await run(async (u, init) => (seen.push([u, init]), { ok: true })), true);
  assert.equal(await run(async () => ({ ok: false })), false);
  assert.equal(await run(() => Promise.reject(new Error("offline"))), false);
  assert.equal(seen[0][0], "/auth/actor");
  assert.equal(seen[0][1].method, "POST");
  assert.equal(f.calls.length, 2);
  assert.equal(f.calls[1].url, `${BASE}/api/of/live-window/session?t=secret`);
  assert.equal(f.calls[1].init.headers["X-Account-Id"], "7");
});

test("in-page renew refused or page script fails: original refusal, no retry", async () => {
  for (const answer of [false, () => Promise.reject(new Error("navigated"))]) {
    const page = fakePage(`${BASE}/`, answer);
    const f = fakeFetch([json(401, { detail: { error: "actor_expired" } })]);
    const r = await createRenewingFetch(f.fn, () => page.wc)(`${BASE}/admin/session/bootstrap`, { method: "POST" });
    assert.equal(r.status, 401);
    assert.equal(f.calls.length, 1);
    assert.equal(page.scripts.length, 1);
  }
});

test("no usable app page (none, other origin, destroyed, crashed): original refusal, no renew, no retry", async () => {
  for (const wc of [
    null,
    fakePage("https://other.example.com/", true).wc,
    { ...fakePage(`${BASE}/`, true).wc, isDestroyed: () => true },
    { ...fakePage(`${BASE}/`, true).wc, isCrashed: () => true },
  ]) {
    const f = fakeFetch([json(401, { detail: { error: "actor_expired" } })]);
    const r = await createRenewingFetch(f.fn, () => wc)(`${BASE}/x`, {});
    assert.equal(r.status, 401);
    assert.deepEqual(await r.json(), { detail: { error: "actor_expired" } });
    assert.equal(f.calls.length, 1);
  }
});

test("actor_missing renews too", async () => {
  const page = fakePage(`${BASE}/`, true);
  const f = fakeFetch([json(401, { detail: { error: "actor_missing" } }), json(200, {})]);
  const r = await createRenewingFetch(f.fn, () => page.wc)(`${BASE}/admin/session/bootstrap`, { method: "POST", body: "{}" });
  assert.equal(r.status, 200);
  assert.equal(f.calls.length, 2);
  assert.equal(page.scripts.length, 1);
});

test("second refusal after renew surfaces as is (no loop)", async () => {
  const page = fakePage(`${BASE}/`, true);
  const f = fakeFetch([json(401, { detail: { error: "actor_expired" } }), json(401, { detail: { error: "actor_expired" } })]);
  const r = await createRenewingFetch(f.fn, () => page.wc)(`${BASE}/admin/session/bootstrap`, { method: "POST" });
  assert.equal(r.status, 401);
  assert.equal(f.calls.length, 2);
  assert.equal(page.scripts.length, 1);
});

test("non-actor 401, other errors and /auth/* never renew", async () => {
  for (const [url, resp] of [
    [`${BASE}/admin/session/bootstrap`, json(401, { detail: "sign in required" })],
    [`${BASE}/admin/session/bootstrap`, json(400, { detail: { error: "actor_expired" } })],
    [`${BASE}/auth/cells`, json(401, { detail: { error: "actor_expired" } })],
  ]) {
    const f = fakeFetch([resp]);
    const r = await createRenewingFetch(f.fn)(url, {});
    assert.equal(r.status, resp.status);
    assert.equal(f.calls.length, 1);
  }
});

test("concurrent refusals share one renewal", async () => {
  let release;
  const gate = new Promise((resolve) => (release = resolve));
  const page = fakePage(`${BASE}/`, () => gate);
  let n = 0;
  const fn = async () => (n++ < 2 ? json(401, { detail: { error: "actor_expired" } }) : json(200, {}));
  const send = createRenewingFetch(fn, () => page.wc);
  const both = Promise.all([send(`${BASE}/x`, {}), send(`${BASE}/y`, {})]);
  await new Promise((resolve) => setTimeout(resolve, 10));
  release(true);
  const [a, b] = await both;
  assert.equal(a.status, 200);
  assert.equal(b.status, 200);
  assert.equal(page.scripts.length, 1);
});

function relayOf(f) {
  return (pathname, init) => createRenewingFetch(f.fn)(`${BASE}${pathname}`, init);
}

test("capture of a Creator the user already has goes to its Cell (X-Account-Id)", async () => {
  const f = fakeFetch([json(200, { cells: ["s02"], accounts: [{ platform: "onlyfans", account_id: "1001", cell: "s02" }] })]);
  assert.deepEqual(await captureHeaders(relayOf(f), "1001"), { "X-Account-Id": "1001" });
  assert.equal(f.calls[0].url, `${BASE}/auth/cells`);
});

test("capture of a new Creator (listing read, account absent) sends no X-Account-Id (intake Cell)", async () => {
  for (const resp of [
    json(200, { cells: ["s02"], accounts: [{ platform: "onlyfans", account_id: "2002", cell: "s02" }] }),
    json(200, { cells: ["s02"], accounts: [{ platform: "fansly", account_id: "1001", cell: "s02" }] }),
    json(200, { cells: ["s02"], accounts: [] }),
  ]) {
    assert.deepEqual(await captureHeaders(relayOf(fakeFetch([resp])), "1001"), {});
  }
});

test("Creator lookup refused: status + text handed back for saveOutcome (signed-out 401 re-arms sign-in)", async () => {
  const signedOut = await captureHeaders(relayOf(fakeFetch([json(401, { detail: { error: "session_required" } })])), "1001");
  assert.deepEqual(signedOut, { refused: { status: 401, text: JSON.stringify({ detail: { error: "session_required" } }) } });
  assert.deepEqual(saveOutcome(signedOut.refused.status, signedOut.refused.text), { status: "ready", error: null, rearm: true });
  const actor = await captureHeaders(relayOf(fakeFetch([json(401, { detail: { error: "actor_expired" } })])), "1001");
  assert.equal(saveOutcome(actor.refused.status, actor.refused.text).rearm, false);
  const down = await captureHeaders(relayOf(fakeFetch([json(503, { detail: { error: "placement_unreadable" } })])), "1001");
  assert.equal(down.refused.status, 503);
});

test("standalone Box (/auth/cells 404, or no cells map like relay-streams): saves as before, no X-Account-Id", async () => {
  for (const resp of [json(404, { detail: "Not Found" }), json(200, { nope: 1 })]) {
    assert.deepEqual(await captureHeaders(relayOf(fakeFetch([resp])), "1001"), {});
  }
});

test("every Add OnlyFans entry point in main.js passes relayFetch", () => {
  const src = fs.readFileSync(path.join(__dirname, "..", "main.js"), "utf8");
  const calls = src.split("\n").filter((line) => line.includes("openOfCaptureFlow("));
  assert.ok(calls.length >= 1);
  for (const line of calls) assert.match(line, /openOfCaptureFlow\(.*, relayFetch\);?$/);
});

test("Creator lookup network/bad-shape failure is no answer (null), never a guess at intake", async () => {
  for (const resp of [
    json(200, { cells: ["s02"] }),
    json(200, null),
    new Response("not json", { status: 200 }),
    () => Promise.reject(new Error("down")),
  ]) {
    assert.equal(await captureHeaders(relayOf(fakeFetch([resp])), "1001"), null);
  }
});

test("isActorRefusal: only 401 with an actor_ error", () => {
  assert.equal(isActorRefusal(401, { detail: { error: "actor_expired" } }), true);
  assert.equal(isActorRefusal(401, { detail: { error: "actor_missing" } }), true);
  assert.equal(isActorRefusal(401, { detail: "sign in required" }), false);
  assert.equal(isActorRefusal(403, { detail: { error: "actor_expired" } }), false);
  assert.equal(isActorRefusal(401, null), false);
});

test("saveOutcome: actor refusal is an error (no rearm), plain 401 re-arms sign-in, others get their message", () => {
  const actor = saveOutcome(401, JSON.stringify({ detail: { error: "actor_expired" } }));
  assert.equal(actor.status, "error");
  assert.match(actor.error, /couldn't refresh your sign-in/);
  assert.equal(actor.rearm, false);
  assert.deepEqual(saveOutcome(401, JSON.stringify({ detail: "sign in required" })), { status: "ready", error: null, rearm: true });
  assert.deepEqual(saveOutcome(401, "not json"), { status: "ready", error: null, rearm: true });
  for (const [status, text, want] of [
    [403, "{}", `${BRAND.name} refused to save this account to you. It may belong to another agency.`],
    [400, JSON.stringify({ detail: "bad curl" }), "OnlyFans' session wasn't accepted (bad curl). Open your Messages again, then Retry save."],
    [422, JSON.stringify({ detail: { message: "x-bc missing" } }), "OnlyFans' session wasn't accepted (x-bc missing). Open your Messages again, then Retry save."],
    [400, "not json", "OnlyFans' session wasn't accepted. Open your Messages again, then Retry save."],
    [503, "{}", `The ${BRAND.name} server had a problem saving. Wait a moment, then Retry save.`],
    [409, "{}", "Saving failed (HTTP 409). Retry save, or see Technical details."],
  ]) {
    assert.deepEqual(saveOutcome(status, text), { status: "error", error: want, rearm: false });
  }
});

test("signal aborted during renewal (capture closed): no retry", async () => {
  const ac = new AbortController();
  const page = fakePage(`${BASE}/`, () => (ac.abort(), true));
  const f = fakeFetch([json(401, { detail: { error: "actor_expired" } })]);
  const r = await createRenewingFetch(f.fn, () => page.wc)(`${BASE}/admin/session/bootstrap`, { method: "POST", signal: ac.signal });
  assert.equal(r.status, 401);
  assert.equal(f.calls.length, 1);
  assert.equal(page.scripts.length, 1);
});
