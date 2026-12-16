import fc from "fast-check";
import { describe, expect, it } from "vitest";

import type { CellMap } from "./cellInbox";
import {
  INITIAL_MAP_LOAD,
  mapLoadReducer,
  planStreams,
  type Proto,
} from "./cellBusReducer";
import {
  CLOSED,
  GRACE_MS,
  OPEN,
  RENEW_GAP_MS,
  STALE_MS,
  TICK_MS,
  decide,
  follow,
  initialBusState,
  type BusState,
  type Scope,
} from "./eventBusReducer";

const FC_OPTS = { seed: 20261216, numRuns: Number(process.env.FC_RUNS) || 80 };

const safeIdArb = fc.stringMatching(/^[a-z0-9]{1,10}$/);

describe("eventBusReducer + cellBusReducer bug properties", () => {
  it("59a3f35a22 planned reopen reports reopening not down and native retry preserves quietSince", () => {
    fc.assert(
      fc.property(
        fc.integer({ min: 1000, max: 1_000_000 }),
        fc.integer({ min: 100, max: 10_000 }),
        (quietAt, delta) => {
          const live: BusState = {
            ...initialBusState,
            scope: "all",
            reported: "up",
            quietSince: quietAt,
            lastEventAt: quietAt,
          };
          const planned = follow(live, { type: "Teardown" }, OPEN);
          expect(planned.state.reported).toBe("reopening");
          expect(planned.effects).toContainEqual({ type: "NotifyConnected", link: "reopening" });

          const outage = follow(live, { type: "Teardown", cause: "stale" }, OPEN);
          expect(outage.state.reported).toBe("down");

          const retrying: BusState = { ...live, nativeRetry: true, quietSince: quietAt };
          const reopened = decide(retrying, { type: "Opened", now: quietAt + delta, ready: OPEN });
          expect(reopened.state.quietSince).toBe(quietAt);
        },
      ),
      FC_OPTS,
    );
  });

  it("daefcc1572 mapLoadReducer ignores stale load failed or denied tokens", () => {
    fc.assert(
      fc.property(
        fc.integer({ min: 1, max: 1000 }),
        fc.integer({ min: 1, max: 1000 }),
        fc.constantFrom("failed" as const, "denied" as const),
        (curLoad, staleLoad, kind) => {
          fc.pre(curLoad !== staleLoad);
          const loading = mapLoadReducer(INITIAL_MAP_LOAD, { type: "start", load: curLoad });
          expect(loading.phase).toBe("loading");
          const afterStale = mapLoadReducer(loading, { type: kind, load: staleLoad });
          expect(afterStale).toBe(loading);
          const afterMatch = mapLoadReducer(loading, { type: kind, load: curLoad });
          expect(afterMatch.phase).toBe(kind === "denied" ? "denied" : "waiting");
        },
      ),
      FC_OPTS,
    );
  });

  it("28c7c07f31 RenewFailed denied stops asking and PassRenewed clears denied state", () => {
    fc.assert(
      fc.property(
        fc.constantFrom("none" as const, "waiting" as const, "failed" as const, "worked" as const, "denied" as const),
        fc.boolean(),
        fc.boolean(),
        fc.option(fc.integer({ min: 1, max: 50 }), { nil: null }),
        fc.boolean(),
        (renew, refused, paused, renewDue, renewArmed) => {
          const s0: BusState = {
            ...initialBusState,
            scope: "all",
            renew,
            refused,
            paused,
            renewDue,
            renewArmed,
          };
          const res = decide(s0, { type: "RenewFailed", outcome: "denied" });
          expect(res.effects).toEqual([]);
          if (renew === "waiting") {
            expect(res.state.renew).toBe("denied");
            expect(res.state.renewDue).toBeNull();
          } else {
            expect(res.state).toEqual(s0);
          }

          const deniedState: BusState = { ...s0, renew: "denied", renewDue: null };
          const cleared = decide(deniedState, { type: "PassRenewed" });
          expect(cleared.state.renew).not.toBe("denied");
          expect(cleared.state.renew).toBe("none");
          if (refused && !paused) {
            expect(cleared.state.refused).toBe(false);
            expect(cleared.effects.some((e) => e.type === "Then" && e.event.type === "Teardown")).toBe(true);
          } else {
            expect(cleared.effects).toEqual([]);
          }
        },
      ),
      FC_OPTS,
    );
  });

  it("5f0f019d00 RenewFailed retry arms RenewDue once per refusal and rejects stale token", () => {
    fc.assert(
      fc.property(fc.integer({ min: 1, max: 500 }), (nextToken) => {
        const s0: BusState = {
          ...initialBusState,
          scope: "all",
          renew: "waiting",
          renewArmed: false,
          nextToken,
        };
        const first = decide(s0, { type: "RenewFailed", outcome: "retry" });
        expect(first.state.renew).toBe("failed");
        expect(first.state.renewArmed).toBe(true);
        expect(first.state.renewDue).toBe(nextToken);
        expect(first.effects).toContainEqual({
          type: "After",
          ms: RENEW_GAP_MS,
          fire: { type: "RenewDue", token: nextToken },
        });

        const second = decide({ ...first.state, renew: "waiting" }, { type: "RenewFailed", outcome: "retry" });
        expect(second.effects).toEqual([]);

        const stale = decide(first.state, { type: "RenewDue", token: nextToken + 99 });
        expect(stale.effects).toEqual([]);
      }),
      FC_OPTS,
    );
  });

  it("42110a2f21 SetScope retains lastEventId only within STALE_MS", () => {
    fc.assert(
      fc.property(
        safeIdArb,
        fc.integer({ min: 100_000, max: 1_000_000 }),
        fc.integer({ min: 0, max: STALE_MS * 2 }),
        (eid, lastIdAt, age) => {
          const s0: BusState = {
            ...initialBusState,
            scope: "all",
            lastEventId: `e:${eid}`,
            lastIdAt,
          };
          const d = decide(s0, { type: "SetScope", scope: "badges", now: lastIdAt + age });
          expect(d.state.lastEventId).toBe(age <= STALE_MS ? `e:${eid}` : "");
        },
      ),
      FC_OPTS,
    );
  });

  it("4569a19c00 id-less Frame keeps cursor age and Connect consumes switchOpen once", () => {
    fc.assert(
      fc.property(
        safeIdArb,
        fc.integer({ min: 10_000, max: 500_000 }),
        fc.integer({ min: 1, max: 50_000 }),
        (eid, idAt, delta) => {
          const s0: BusState = {
            ...initialBusState,
            scope: "all",
            opened: true,
            switchOpen: true,
            lastEventId: `e:${eid}`,
            lastIdAt: idAt,
          };
          const f = decide(s0, { type: "Frame", now: idAt + delta, ready: OPEN, id: "", events: [] });
          expect(f.state.lastEventId).toBe(`e:${eid}`);
          expect(f.state.lastIdAt).toBe(idAt);

          const c1 = follow({ ...s0, lastEventId: "" }, { type: "Connect", gen: s0.gen }, null);
          expect(c1.state.switchOpen).toBe(false);
          expect(c1.state.resyncOnOpen).toBe(false);

          const c2 = follow(c1.state, { type: "Connect", gen: c1.state.gen }, null);
          expect(c2.state.resyncOnOpen).toBe(true);
        },
      ),
      FC_OPTS,
    );
  });

  it("b58e4c86fe MaybeRetry on CLOSED renews once when stale and suppresses while waiting or worked", () => {
    fc.assert(
      fc.property(
        fc.integer({ min: RENEW_GAP_MS, max: 1_000_000 }),
        fc.constantFrom("none" as const, "failed" as const, "waiting" as const, "worked" as const, "denied" as const),
        (now, renewState) => {
          const s0: BusState = {
            ...initialBusState,
            scope: "all",
            renew: renewState,
            renewAskedAt: 0,
          };
          const d = follow(s0, { type: "MaybeRetry", gen: s0.gen, now }, CLOSED);
          const wantsRenew = renewState === "none" || renewState === "failed";
          expect(d.effects.some((e) => e.type === "Renew")).toBe(wantsRenew);
          expect(d.state.refused).toBe(true);
          if (wantsRenew) expect(d.state.renew).toBe("waiting");
        },
      ),
      FC_OPTS,
    );
  });

  it("13b21bd403 planStreams opens badge streams on non-target cells only on h2/h3 ok proto", () => {
    fc.assert(
      fc.property(
        safeIdArb,
        safeIdArb,
        fc.constantFrom("ok" as Proto, "unknown" as Proto, "h1" as Proto),
        (a1, a2, proto) => {
          fc.pre(a1 !== a2);
          const map: CellMap = {
            actor: "owner:1",
            grant_gen: 1,
            placement_gen: 1,
            control: "https://ctrl.test",
            cells: ["https://ctrl.test", "https://c1.test", "https://c2.test"],
            accounts: [
              { account_id: a1, cell: "https://c1.test", platform: "onlyfans" },
              { account_id: a2, cell: "https://c2.test", platform: "onlyfans" },
            ],
          };
          const planned = planStreams(map, `model:${a1}` as Scope, proto);
          if (proto === "h1") {
            expect(planned).toEqual([]);
          } else {
            const c2 = planned.find((p) => p.cell === "https://c2.test");
            if (proto === "ok") {
              expect(c2).toEqual({ cell: "https://c2.test", scope: "badges", accounts: [a2] });
            } else {
              expect(c2).toBeUndefined();
            }
          }
        },
      ),
      FC_OPTS,
    );
  });

  it("ae4653838e StaleTick grants grace on late tick and closes with stale cause otherwise", () => {
    fc.assert(
      fc.property(
        fc.integer({ min: 100_000, max: 1_000_000 }),
        fc.integer({ min: 1, max: 30_000 }),
        (base, lateExtra) => {
          const onTime: BusState = {
            ...initialBusState,
            scope: "all",
            quietSince: base,
            lastTickAt: base + STALE_MS - TICK_MS,
          };
          const staleNow = base + STALE_MS;
          const dClose = decide(onTime, { type: "StaleTick", now: staleNow, ready: OPEN });
          expect(dClose.effects).toContainEqual({ type: "Then", event: { type: "Teardown", cause: "stale" } });

          const lateState: BusState = {
            ...onTime,
            lastTickAt: staleNow - 3 * TICK_MS - lateExtra,
          };
          const dGrace = decide(lateState, { type: "StaleTick", now: staleNow, ready: OPEN });
          expect(dGrace.effects).toEqual([]);
          expect(dGrace.state.graceUntil).toBe(staleNow + GRACE_MS);
        },
      ),
      FC_OPTS,
    );
  });
});
