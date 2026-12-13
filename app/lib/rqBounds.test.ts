import { QueryClient } from "@tanstack/react-query";
import { describe, expect, it } from "vitest";

import {
  attachRqBounds,
  DEFAULT_INACTIVE_CAP,
  INACTIVE_FAMILY_CAPS,
  trimInactiveQueries,
} from "./rqBounds";

describe("rqBounds", () => {
  it("evicts oldest inactive per-fan auxiliary queries while keeping active, persisted, last-good, and 100 messages", () => {
    const qc = new QueryClient();
    const used = new Map<string, number>();
    let t = 1_000;
    const seed = (key: readonly unknown[], value: unknown = { ok: true }) => {
      qc.setQueryData(key, value);
      const q = qc.getQueryCache().find({ queryKey: key, exact: true })!;
      used.set(q.queryHash, ++t);
      return q;
    };

    for (let i = 0; i < 120; i++) seed(["messages", "a1", i]);
    for (let i = 0; i < 120; i++) seed(["messages-local-seed", "a1", i]);
    for (let i = 0; i < 40; i++) seed(["msg-attribution", "fan", "a1", i, `t${i}`]);
    for (let i = 0; i < 65; i++) seed(["fan-chat-media", "a1", i]);
    for (let i = 0; i < 65; i++) seed(["fan-insights", "a1", i]);
    for (let i = 0; i < 40; i++) seed(["custom-unbounded", "a1", i]);
    seed(["chats", "model", "a1", null, null, null, 25]);
    seed(["accounts"]);
    seed(["of-mirror-data", "a1", "/r"]);
    seed(["shifts", "timesheet", "/s"]);

    const active = seed(["msg-attribution", "fan", "a1", "active", "now"]);
    used.set(active.queryHash, 1);
    const unsubObs = qc.getQueryCache().subscribe(() => {});
    const fakeObserver = { onQueryUpdate: () => {}, setResult: () => {}, options: {} } as never;
    active.addObserver(fakeObserver);

    trimInactiveQueries(qc, (q) => used.get(q.queryHash) ?? q.state.dataUpdatedAt);

    expect(qc.getQueryCache().findAll({ queryKey: ["messages"] })).toHaveLength(INACTIVE_FAMILY_CAPS.messages);
    expect(qc.getQueryCache().findAll({ queryKey: ["messages-local-seed"] })).toHaveLength(
      INACTIVE_FAMILY_CAPS["messages-local-seed"],
    );
    expect(qc.getQueryData(["messages", "a1", 0])).toBeUndefined();
    expect(qc.getQueryData(["messages", "a1", 119])).toEqual({ ok: true });

    expect(qc.getQueryCache().findAll({ queryKey: ["msg-attribution"] })).toHaveLength(INACTIVE_FAMILY_CAPS["msg-attribution"] + 1);
    expect(qc.getQueryData(["msg-attribution", "fan", "a1", "active", "now"])).toEqual({ ok: true });
    expect(qc.getQueryData(["msg-attribution", "fan", "a1", 0, "t0"])).toBeUndefined();
    expect(qc.getQueryData(["msg-attribution", "fan", "a1", 39, "t39"])).toEqual({ ok: true });

    expect(qc.getQueryCache().findAll({ queryKey: ["fan-chat-media"] })).toHaveLength(INACTIVE_FAMILY_CAPS["fan-chat-media"]);
    expect(qc.getQueryCache().findAll({ queryKey: ["fan-insights"] })).toHaveLength(INACTIVE_FAMILY_CAPS["fan-insights"]);
    expect(qc.getQueryCache().findAll({ queryKey: ["custom-unbounded"] })).toHaveLength(DEFAULT_INACTIVE_CAP);

    expect(qc.getQueryData(["chats", "model", "a1", null, null, null, 25])).toEqual({ ok: true });
    expect(qc.getQueryData(["accounts"])).toEqual({ ok: true });
    expect(qc.getQueryData(["of-mirror-data", "a1", "/r"])).toEqual({ ok: true });
    expect(qc.getQueryData(["shifts", "timesheet", "/s"])).toEqual({ ok: true });

    active.removeObserver(fakeObserver);
    unsubObs();
    qc.clear();
  });

  it("attachRqBounds trims excess inactive entries automatically on cache updates", async () => {
    const qc = new QueryClient();
    const stop = attachRqBounds(qc);
    try {
      for (let i = 0; i < 30; i++) qc.setQueryData(["msg-attribution", "a1", i], { i });
      await Promise.resolve();
      expect(qc.getQueryCache().findAll({ queryKey: ["msg-attribution"] })).toHaveLength(
        INACTIVE_FAMILY_CAPS["msg-attribution"],
      );
    } finally {
      stop();
      qc.clear();
    }
  });
});
