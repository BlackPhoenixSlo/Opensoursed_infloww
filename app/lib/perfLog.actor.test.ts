import { afterEach, beforeAll, expect, it, vi } from "vitest";

import { setPerfIdentity } from "./perfIdentity";
import { perfLog } from "./perfLog";

afterEach(() => {
  setPerfIdentity("user", null);
  setPerfIdentity("chatter", null);
  vi.unstubAllGlobals();
});

async function batches(run: () => void): Promise<{ actor: unknown; ops: string[] }[]> {
  const fetch = vi.fn(() => Promise.resolve(new Response("{}")));
  vi.stubGlobal("fetch", fetch);
  run();
  await new Promise((r) => setTimeout(r, 0));
  return fetch.mock.calls.map((c) => {
    const body = JSON.parse(String(((c as unknown[])[1] as RequestInit).body));
    return { actor: body.actor, ops: body.events.map((e: { opId: string }) => e.opId) };
  });
}

beforeAll(async () => {
  await batches(() => { for (let i = 0; i < 49; i++) perfLog(`warm:${i}:x`, "chat.list", "requested"); });
});

it("events keep the actor signed in when they were emitted, one batch each", async () => {
  const sent = await batches(() => {
    setPerfIdentity("chatter", "a");
    for (let i = 0; i < 10; i++) perfLog(`a:${i}:x`, "chat.list", "requested");
    setPerfIdentity("chatter", "b");
    for (let i = 0; i < 40; i++) perfLog(`b:${i}:x`, "chat.list", "requested");
  });
  expect(sent.map((b) => [b.actor, b.ops.length])).toEqual([["chatter:a", 10], ["chatter:b", 40]]);
  expect(sent[0].ops.every((op) => op.startsWith("a:"))).toBe(true);
});

it.each([
  ["nobody known yet", null, null, null],
  ["owner session", "u1", null, "user:u1"],
  ["chatter session", null, "c1", "chatter:c1"],
  ["both cookies: the owner wins, as on the relay", "u1", "c1", "user:u1"],
])("actor, %s", async (n, user, chatter, want) => {
  const sent = await batches(() => {
    setPerfIdentity("user", user);
    setPerfIdentity("chatter", chatter);
    for (let i = 0; i < 50; i++) perfLog(`${n}:${i}:x`, "chat.list", "requested");
  });
  expect(sent.map((b) => b.actor)).toEqual([want]);
});

it("an op that spans a sign-in change keeps the actor of its first phase", async () => {
  const sent = await batches(() => {
    setPerfIdentity("chatter", "a");
    perfLog("span:1:x", "chat.list", "requested");
    setPerfIdentity("chatter", "b");
    perfLog("span:1:x", "chat.list", "delivered");
    perfLog("span:1:x", "chat.list", "painted");
    perfLog("span:1:x", "chat.list", "requested");
    for (let i = 0; i < 46; i++) perfLog(`b2:${i}:x`, "chat.list", "requested");
  });
  expect(sent.map((b) => [b.actor, b.ops.length])).toEqual([["chatter:a", 3], ["chatter:b", 47]]);
});

it("a span's done frees its actor: the opId reused after a sign-in change takes the new actor", async () => {
  const sent = await batches(() => {
    setPerfIdentity("chatter", "a");
    perfLog("long:1:x", "chat.open", "start");
    setPerfIdentity("chatter", "b");
    perfLog("long:1:x", "chat.open", "done");
    perfLog("long:1:x", "chat.open", "start");
    for (let i = 0; i < 47; i++) perfLog(`b3:${i}:x`, "chat.list", "requested");
  });
  expect(sent.map((b) => [b.actor, b.ops.length])).toEqual([["chatter:a", 2], ["chatter:b", 48]]);
});
