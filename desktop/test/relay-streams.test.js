"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const { RelayStreams, streamPlan, streamPath } = require("../lib/relay-streams");
const { SeenKeys } = require("../lib/relay-notices");

const MAP = {
  cells: ["s02", "s03"],
  accounts: [{ account_id: "111", cell: "s02" }, { account_id: "112", cell: "s02" }, { account_id: "221", cell: "s03" }],
};

test("plan: Box keeps one bare stream, Cell mode one per Cell, unknown asks again", () => {
  assert.deepEqual(streamPlan(404, null), [""]);
  assert.deepEqual(streamPlan(200, { ok: true }), [""]);
  assert.deepEqual(streamPlan(200, MAP), ["s02", "s03"]);
  assert.deepEqual(streamPlan(200, { cells: ["s02"], accounts: [] }), []);
  assert.equal(streamPlan(503, null), null);
  assert.equal(streamPlan(401, null), null);
  assert.equal(streamPath(""), "/events?scope=all");
  assert.equal(streamPath("s03"), "/events?scope=all&cell=s03");
});

function harness(answers) {
  const made = [];
  const timers = [];
  const s = new RelayStreams({
    readCells: async () => answers.shift(),
    makeClient: (path) => {
      const c = { path, started: 0, stopped: 0, kicked: 0, start() { this.started++; }, stop() { this.stopped++; }, kick() { this.kicked++; } };
      made.push(c);
      return c;
    },
    setTimer: (fn, ms) => { timers.push({ fn, ms }); return timers.length; },
    clearTimer: () => {},
  });
  return { s, made, timers };
}

test("Cell mode: one stream per Cell, each with &cell=, reconnecting on its own", async () => {
  const { s, made } = harness([{ status: 200, body: MAP }]);
  await s.restart();
  assert.deepEqual(made.map((c) => c.path), ["/events?scope=all&cell=s02", "/events?scope=all&cell=s03"]);
  assert.ok(made.every((c) => c.started === 1));
  s.kick();
  assert.ok(made.every((c) => c.kicked === 1));
});

test("Box: exactly today's single bare stream", async () => {
  const { s, made } = harness([{ status: 404, body: null }]);
  await s.restart();
  assert.deepEqual(made.map((c) => c.path), ["/events?scope=all"]);
});

test("map read fails: no bare stream, retries soon; a later map change adds and drops Cells", async () => {
  const { s, made, timers } = harness([
    { status: 503, body: null },
    { status: 200, body: MAP },
    { status: 200, body: { cells: ["s03", "s04"], accounts: [{ account_id: "221", cell: "s03" }, { account_id: "111", cell: "s04" }] } },
  ]);
  await s.restart();
  assert.equal(made.length, 0);
  assert.equal(timers.at(-1).ms, 30000);
  await timers.at(-1).fn();
  assert.deepEqual(s.keys(), ["s02", "s03"]);
  assert.equal(timers.at(-1).ms, 15 * 60000);
  await timers.at(-1).fn();
  assert.deepEqual(s.keys().sort(), ["s03", "s04"]);
  assert.equal(made.find((c) => c.path.endsWith("s02")).stopped, 1);
  assert.equal(made.filter((c) => c.path.endsWith("s03")).length, 1);
});

test("stop closes every stream and a late map answer opens none", async () => {
  let release;
  const s = new RelayStreams({
    readCells: () => new Promise((r) => { release = r; }),
    makeClient: () => { throw new Error("must not open"); },
    setTimer: () => 0, clearTimer: () => {},
  });
  const p = s.restart();
  s.stop();
  release({ status: 200, body: MAP });
  await p;
  assert.deepEqual(s.keys(), []);
});

test("kick replans when placement or actor changes, restarting clients on actor switch", async () => {
  const { s, made } = harness([
    { status: 200, body: { actor: "user:a", cells: ["s02"], accounts: [{ account_id: "1", cell: "s02" }] } },
    { status: 200, body: { actor: "user:b", cells: ["s02", "s03"], accounts: [{ account_id: "2", cell: "s03" }] } },
    { status: 200, body: { actor: "user:c", cells: ["s03"], accounts: [{ account_id: "3", cell: "s03" }] } },
  ]);
  await s.restart();
  assert.deepEqual(s.keys(), ["s02"]);
  await s.kick();
  assert.deepEqual(s.keys(), ["s03"]);
  assert.equal(made[0].stopped, 1);
  const s03First = made.find((c) => c.path.endsWith("s03"));
  await s.kick();
  assert.deepEqual(s.keys(), ["s03"]);
  assert.equal(s03First.stopped, 1, "same Cell id must restart when actor changes");
  assert.equal(made.filter((c) => c.path.endsWith("s03")).length, 2);
});

test("401/403 stops open streams and clears actor while 503 preserves them", async () => {
  const { s, made } = harness([
    { status: 200, body: { actor: "user:a", cells: ["s02"], accounts: [{ account_id: "1", cell: "s02" }] } },
    { status: 503, body: null },
    { status: 401, body: null },
    { status: 200, body: { actor: "user:a", cells: ["s02"], accounts: [{ account_id: "1", cell: "s02" }] } },
  ]);
  await s.restart();
  assert.deepEqual(s.keys(), ["s02"]);
  await s.replan();
  assert.deepEqual(s.keys(), ["s02"]);
  assert.equal(made[0].stopped, 0);
  await s.replan();
  assert.deepEqual(s.keys(), []);
  assert.equal(made[0].stopped, 1);
  await s.replan();
  assert.deepEqual(s.keys(), ["s02"]);
  assert.equal(made.length, 2);
});

test("the same DM arriving on two Cell streams pings once", () => {
  const seen = new SeenKeys();
  const n = { id: "111:9001" };
  assert.equal([n, n].filter((x) => seen.claim(x.id)).length, 1);
});
