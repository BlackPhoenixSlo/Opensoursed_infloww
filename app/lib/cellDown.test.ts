import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { resetCellFlagForTests } from "@/lib/cellFlag";
import { accountWaitKey, controlWaitsHeld, controlWatch } from "./controlWait";
import { askCells, cellBundle, cellQuietWait, setCellQuietMsForTests, useStreamReconnecting, cellIsDown, currentCellMap, eachCell, eachCellSettled, forgetCellMap, loadCellMap, noteAccountRead, noteCellLive, onCellsUp, refreshCellMap, retryDownCells, useCellsUpdating, useDownCells, useInboxCellStatus } from "./cellMap";
import type { CellMap } from "./cellInbox";
import { acrossCells } from "./cellStats";
import { dispatchDeployNotice, useUpdatingBanner } from "./deployNotice";
import { relay, RelayError } from "./relay";
import { relayUnreachable, resetRelayUpdating } from "./relayUpdating";
import { CELL_QUIET_MS } from "./cellUpdating";

beforeEach(() => setCellQuietMsForTests(0));

const MAP: CellMap = {
  actor: "user:u1", grant_gen: 1, placement_gen: 1, cells: ["s02", "s03"], control: "s01",
  accounts: [
    { platform: "onlyfans", account_id: "10", cell: "s02" }, { platform: "fansly", account_id: "10", cell: "s03" },
    { platform: "onlyfans", account_id: "30", cell: "s03" },
  ],
};
const gone = () => new RelayError(502, null, "HTTP 502");

let meta: HTMLMetaElement;
beforeEach(() => {
  meta = document.createElement("meta");
  meta.name = "oi-cells";
  document.head.append(meta);
  resetCellFlagForTests();
});
afterEach(() => { meta.remove(); resetCellFlagForTests(); forgetCellMap(); vi.restoreAllMocks(); vi.unstubAllGlobals(); vi.useRealTimers(); });

function cells(down: Set<string>, rows: (cell: string) => unknown = (c) => ({ rows: [c] })) {
  return vi.spyOn(relay, "get").mockImplementation((async (path: string, ctx?: { cellId?: string }) => {
    if (path === "/auth/cells") return MAP;
    if (ctx?.cellId && down.has(ctx.cellId)) throw gone();
    return rows(ctx?.cellId ?? "");
  }) as typeof relay.get);
}
const merge = (parts: { rows: string[] }[]) => ({ rows: parts.flatMap((p) => p.rows) });

describe("cellIsDown", () => {
  it.each([
    ["edge 502", gone(), true],
    ["edge 504", new RelayError(504, null), true],
    ["edge 502, empty text body", new RelayError(502, ""), true],
    ["live Relay's structured 503 (grant_age_exceeded)", new RelayError(503, { detail: { error: "grant_age_exceeded" } }), false],
    ["live Relay's structured 502 (proxy_unreachable)", new RelayError(502, { detail: { upstream_status: "proxy_unreachable" } }), false],
    ["OF upstream 502 through a live Relay", new RelayError(502, { detail: { upstream_status: 500 } }), false],
    ["403 refusal", new RelayError(403, null), false],
    ["TypeError in app code", new TypeError("Cannot read properties of undefined"), false],
    ["JSON parse failure", new SyntaxError("invalid JSON"), false],
    ["500 bug", new RelayError(500, null), false],
    ["network failure", new TypeError("Failed to fetch"), true],
    ["deadline", Object.assign(new Error("t"), { name: "TimeoutError" }), true],
    ["caller abort", Object.assign(new Error("a"), { name: "AbortError" }), false],
  ])("%s -> %s", (_n, e, want) => {
    expect(cellIsDown(e)).toBe(want);
  });
});

describe("a Cell back within 37 s shows nothing", () => {
  beforeEach(() => setCellQuietMsForTests(CELL_QUIET_MS));

  async function downS03() {
    vi.useFakeTimers();
    vi.stubGlobal("fetch", vi.fn(async () => Response.json({ cell: "s03", ready: false })));
    cells(new Set());
    await loadCellMap();
    const hook = renderHook(() => ({ down: useDownCells(), grey: useInboxCellStatus(undefined).grey, banner: useCellsUpdating(), held: useStreamReconnecting() }));
    act(() => noteAccountRead("30", gone()));
    return hook;
  }

  it("down 36 s then back: no chip, no grey, no banner at any point", async () => {
    const hook = await downS03();
    const quiet = () => expect(hook.result.current).toMatchObject({ down: [], grey: new Set() });
    quiet();
    await act(() => vi.advanceTimersByTimeAsync(CELL_QUIET_MS - 1_000));
    quiet();
    act(() => noteAccountRead("30"));
    await act(() => vi.advanceTimersByTimeAsync(CELL_QUIET_MS));
    quiet();
  });

  it("still down at 37 s: the chip and the Cell's Creators show from then on", async () => {
    const hook = await downS03();
    await act(() => vi.advanceTimersByTimeAsync(CELL_QUIET_MS - 1));
    expect(hook.result.current.down).toEqual([]);
    await act(() => vi.advanceTimersByTimeAsync(1));
    expect(hook.result.current.down.map((d) => d.cell)).toEqual(["s03"]);
    act(() => noteAccountRead("30"));
    expect(hook.result.current.down).toEqual([]);
  });

  it("a send waits for its Cell: released when the Cell answers, or at 37 s; a live Cell never waits", async () => {
    await downS03();
    let sent = false;
    void cellQuietWait("30").then(() => { sent = true; });
    await act(() => vi.advanceTimersByTimeAsync(10_000));
    expect(sent).toBe(false);
    act(() => noteAccountRead("30"));
    await act(() => vi.advanceTimersByTimeAsync(0));
    expect(sent).toBe(true);

    act(() => noteAccountRead("30", gone()));
    let late = false;
    void cellQuietWait("30").then(() => { late = true; });
    await act(() => vi.advanceTimersByTimeAsync(CELL_QUIET_MS - 1));
    expect(late).toBe(false);
    await act(() => vi.advanceTimersByTimeAsync(1));
    expect(late).toBe(true);

    let now = false;
    void cellQuietWait("unknown").then(() => { now = true; });
    await act(() => vi.advanceTimersByTimeAsync(0));
    expect(now).toBe(true);
  });

  it("cellQuietWait matches (platform, account_id) on duplicate IDs across platforms", async () => {
    await downS03();
    let ofDone = false;
    let fyDone = false;
    void cellQuietWait("10", "onlyfans").then(() => { ofDone = true; });
    void cellQuietWait("10", "fansly").then(() => { fyDone = true; });
    await act(() => vi.advanceTimersByTimeAsync(0));
    expect(ofDone).toBe(true);
    expect(fyDone).toBe(false);
    act(() => noteAccountRead("10", undefined, false, "fansly"));
    await act(() => vi.advanceTimersByTimeAsync(0));
    expect(fyDone).toBe(true);
  });

  it("duplicate IDs across a loud Cell and a quiet Cell never hide the loud Cell", async () => {
    const hook = await downS03();
    await act(() => vi.advanceTimersByTimeAsync(CELL_QUIET_MS));
    expect(hook.result.current.down.map((d) => d.cell)).toEqual(["s03"]);
    act(() => noteAccountRead("10", gone(), false, "onlyfans"));
    expect(hook.result.current.down.map((d) => d.cell)).toEqual(["s03"]);
    expect(hook.result.current.down[0].accounts.some((a) => a.account_id === "10" && a.platform === "fansly")).toBe(true);
  });

  it("placement refresh wakes sends moved to a healthy Cell and preserves down Cell's deadline", async () => {
    const hook = await downS03();
    let movedDone = false;
    let stayedDone = false;
    void cellQuietWait("30", "onlyfans").then(() => { movedDone = true; });
    void cellQuietWait("10", "fansly").then(() => { stayedDone = true; });
    await act(() => vi.advanceTimersByTimeAsync(20_000));
    expect([movedDone, stayedDone]).toEqual([false, false]);
    const movedMap: CellMap = {
      ...MAP, placement_gen: 2,
      accounts: [
        { platform: "onlyfans", account_id: "10", cell: "s02" },
        { platform: "fansly", account_id: "10", cell: "s03" },
        { platform: "onlyfans", account_id: "30", cell: "s02" },
      ],
    };
    vi.spyOn(relay, "get").mockImplementation((async (path: string) => (path === "/auth/cells" ? movedMap : {})) as typeof relay.get);
    await act(async () => { await refreshCellMap(true); await vi.advanceTimersByTimeAsync(0); });
    expect(movedDone).toBe(true);
    expect(stayedDone).toBe(false);
    expect(hook.result.current.down).toEqual([]);
    await act(() => vi.advanceTimersByTimeAsync(CELL_QUIET_MS - 20_000));
    expect(stayedDone).toBe(true);
    expect(hook.result.current.down.map((d) => d.cell)).toEqual(["s03"]);
  });

  it("forgetCellMap wakes waiting sends immediately", async () => {
    await downS03();
    let woke = false;
    void cellQuietWait("30").then(() => { woke = true; });
    await act(() => vi.advanceTimersByTimeAsync(5_000));
    expect(woke).toBe(false);
    act(() => forgetCellMap());
    await act(() => vi.advanceTimersByTimeAsync(0));
    expect(woke).toBe(true);
  });

  it("ambiguous bare account_id across platforms does not mutate either Cell's health", async () => {
    const hook = await downS03();
    await act(() => vi.advanceTimersByTimeAsync(CELL_QUIET_MS));
    expect(hook.result.current.down.map((d) => d.cell)).toEqual(["s03"]);
    act(() => noteAccountRead("10"));
    expect(hook.result.current.down.map((d) => d.cell)).toEqual(["s03"]);
    act(() => noteAccountRead("10", gone()));
    expect(hook.result.current.down.map((d) => d.cell)).toEqual(["s03"]);
  });

  it("same-actor refresh removes a moved Creator from a still-down loud Cell chip and caps wait at 37 s across moves", async () => {
    const hook = await downS03();
    let movedDone = false;
    void cellQuietWait("30", "onlyfans").then(() => { movedDone = true; });
    await act(() => vi.advanceTimersByTimeAsync(CELL_QUIET_MS - 2_000));
    act(() => noteAccountRead("10", gone(), false, "onlyfans"));
    const movedMap: CellMap = {
      ...MAP, placement_gen: 2,
      accounts: [
        { platform: "onlyfans", account_id: "10", cell: "s02" },
        { platform: "fansly", account_id: "10", cell: "s03" },
        { platform: "onlyfans", account_id: "30", cell: "s02" },
      ],
    };
    vi.spyOn(relay, "get").mockImplementation((async (path: string) => (path === "/auth/cells" ? movedMap : {})) as typeof relay.get);
    await act(async () => { await refreshCellMap(true); await vi.advanceTimersByTimeAsync(2_000); });
    expect(movedDone).toBe(true);
    const s03 = hook.result.current.down.find((d) => d.cell === "s03");
    expect(s03?.accounts.map((a) => `${a.platform}:${a.account_id}`)).toEqual(["fansly:10"]);
  });
});

describe("down Cell rule in the fan-out helper", () => {
  it("exclude: answered Cells merge, the down Cell's Creators (platform, id) are listed", async () => {
    cells(new Set(["s03"]));
    const hook = renderHook(() => useDownCells());
    const got = await act(() => acrossCells("/admin/proxies", merge, { exclude: true }));
    expect(got).toEqual({ rows: ["s02"] });
    expect(hook.result.current).toEqual([{ cell: "s03", accounts: [MAP.accounts[1], MAP.accounts[2]] }]);
  });

  it("default stays strict: a down Cell fails the read but is still listed", async () => {
    cells(new Set(["s03"]));
    const hook = renderHook(() => useDownCells());
    await act(() => expect(acrossCells("/admin/stats/revenue", merge)).rejects.toThrow("HTTP 502"));
    expect(hook.result.current.map((d) => d.cell)).toEqual(["s03"]);
  });

  it("exclude: every Cell down still fails; a 4xx is a refusal, not a down Cell", async () => {
    cells(new Set(["s02", "s03"]));
    await expect(eachCell((c) => relay.get(`/x`, { cellId: c }), { exclude: true })).rejects.toThrow("HTTP 502");
    vi.restoreAllMocks();
    forgetCellMap();
    vi.spyOn(relay, "get").mockImplementation((async (path: string, ctx?: { cellId?: string }) => {
      if (path === "/auth/cells") return MAP;
      if (ctx?.cellId === "s03") throw new RelayError(403, null, "forbidden");
      return { rows: ["s02"] };
    }) as typeof relay.get);
    const hook = renderHook(() => useDownCells());
    await act(() => expect(acrossCells("/x", merge, { exclude: true })).rejects.toThrow("forbidden"));
    expect(hook.result.current).toEqual([]);
  });

  it.each<[string, () => Promise<unknown>]>([
    ["an inbox answer", async () => askCells(await loadCellMap(), ["30"], undefined, async () => ({ value: 1, partial: [] }))],
    ["a fan-out read", () => eachCellSettled(async () => 1)],
  ])("%s from the Cell clears its chip even while /livez?cell= says not ready", async (_, read) => {
    vi.useFakeTimers();
    vi.stubGlobal("fetch", vi.fn(async () => Response.json({ cell: "s03", ready: false })));
    cells(new Set(["s03"]));
    const hook = renderHook(() => useDownCells());
    await act(() => acrossCells("/x", merge, { exclude: true }));
    expect(hook.result.current.map((d) => d.cell)).toEqual(["s03"]);
    await act(async () => { await read(); });
    expect(hook.result.current).toEqual([]);
  });

  it("a probe answer from an earlier outage never clears a later one; Retry mid-probe sends no second /livez", async () => {
    vi.useFakeTimers();
    const answers: ((ready: boolean) => void)[] = [];
    const livez = vi.fn((_url: string) => new Promise<Response>((resolve) => {
      answers.push((ready) => resolve(Response.json({ cell: "s03", ready })));
    }));
    vi.stubGlobal("fetch", livez);
    cells(new Set(["s03"]));
    const hook = renderHook(() => useDownCells());
    await act(() => acrossCells("/x", merge, { exclude: true }));
    await act(() => vi.advanceTimersByTimeAsync(2_000));
    retryDownCells();
    expect(livez).toHaveBeenCalledTimes(1);
    forgetCellMap();
    await act(() => acrossCells("/x", merge, { exclude: true }));
    await act(async () => { answers[0](true); await vi.advanceTimersByTimeAsync(0); });
    expect(hook.result.current.map((d) => d.cell)).toEqual(["s03"]);
    await act(() => vi.advanceTimersByTimeAsync(2_000));
    expect(livez).toHaveBeenCalledTimes(2);
    await act(async () => { answers[1](true); await vi.advanceTimersByTimeAsync(0); });
    expect(hook.result.current).toEqual([]);
  });

  it("a probe outlasts the edge's 2.5 s retry (4 s timeout); gaps grow from 2 s to a 10 s cap, one in flight", async () => {
    vi.useFakeTimers();
    const timeout = vi.spyOn(AbortSignal, "timeout").mockImplementation((ms) => {
      const c = new AbortController();
      setTimeout(() => c.abort(new DOMException("signal timed out", "TimeoutError")), ms);
      return c.signal;
    });
    let open = 0;
    let most = 0;
    const at: number[] = [];
    const livez = vi.fn((_url: string, init?: RequestInit) => new Promise<Response>((_, reject) => {
      at.push(Date.now());
      most = Math.max(most, ++open);
      init?.signal?.addEventListener("abort", () => { open--; reject(init.signal!.reason); });
    }));
    vi.stubGlobal("fetch", livez);
    const t0 = Date.now();
    cells(new Set(["s03"]));
    await act(() => acrossCells("/x", merge, { exclude: true }));
    await act(() => vi.advanceTimersByTimeAsync(45_000));
    expect(timeout).toHaveBeenCalledWith(4_000);
    const gaps = at.map((t, i) => Math.round((t - (i ? at[i - 1] : t0)) / 100) * 100);
    expect(gaps).toEqual([2_000, 4_000, 8_000, 10_000, 10_000, 10_000]);
    expect(most).toBe(1);
  });

  it("a single-Creator read's edge 502 marks its Cell down and probes it; the next answer clears it and names the Cell", async () => {
    vi.useFakeTimers();
    const livez = vi.fn(async (_url: string) => Response.json({ cell: "s03", ready: false }));
    vi.stubGlobal("fetch", livez);
    cells(new Set());
    await loadCellMap();
    const up = vi.fn();
    const off = onCellsUp(up);
    const hook = renderHook(() => useDownCells());
    act(() => noteAccountRead("30", new RelayError(503, { detail: { error: "grant_age_exceeded" } })));
    expect(hook.result.current).toEqual([]);
    act(() => noteAccountRead("30", gone()));
    expect(hook.result.current.map((d) => d.cell)).toEqual(["s03"]);
    await act(() => vi.advanceTimersByTimeAsync(2_000));
    expect(livez.mock.calls.map(([u]) => u)).toEqual(["/livez?cell=s03"]);
    act(() => noteAccountRead("30"));
    expect(hook.result.current).toEqual([]);
    expect(up).toHaveBeenCalledWith("s03");
    off();
  });

  it("a Cell's stream: a socket error on a Cell failing /livez marks it down, a reopen clears it; Control alone (no Creators) is never listed", async () => {
    let ready = true;
    vi.stubGlobal("fetch", vi.fn(async (url: string) => Response.json({ cell: new URL(url, "http://x").searchParams.get("cell"), ready })));
    cells(new Set());
    await loadCellMap();
    const hook = renderHook(() => useDownCells());
    const errored = (cell: string) => act(async () => { noteCellLive(cell, false); await new Promise((r) => setTimeout(r, 0)); });
    await errored("s02");
    expect(hook.result.current).toEqual([]);
    ready = false;
    await errored("s01");
    expect(hook.result.current).toEqual([]);
    await errored("s02");
    expect(hook.result.current.map((d) => d.cell)).toEqual(["s02"]);
    act(() => noteCellLive("s02", true));
    expect(hook.result.current).toEqual([]);
  });

  describe("a stream error's /livez check", () => {
    let checks: PromiseWithResolvers<Response>[];
    const answer = (i: number, ready: boolean) => act(async () => {
      checks[i].resolve(Response.json({ cell: "s02", ready }));
      await new Promise((r) => setTimeout(r, 0));
    });
    beforeEach(() => {
      checks = [];
      vi.stubGlobal("fetch", vi.fn(() => {
        const c = Promise.withResolvers<Response>();
        checks.push(c);
        return c.promise;
      }));
    });

    it("an older check that finishes after a newer one changes nothing", async () => {
      cells(new Set());
      await loadCellMap();
      const hook = renderHook(() => useDownCells());
      noteCellLive("s02", false);
      noteCellLive("s02", true);
      noteCellLive("s02", false);
      expect(checks).toHaveLength(2);
      await answer(0, false);
      expect(hook.result.current).toEqual([]);
      await answer(1, true);
      expect(hook.result.current).toEqual([]);
    });

    it("a scope change mid-check leaves no doubt behind", async () => {
      const get = cells(new Set());
      await loadCellMap();
      noteCellLive("s02", false);
      get.mockImplementation((async () => ({ ...MAP, placement_gen: 2 })) as typeof relay.get);
      await refreshCellMap(true);
      noteCellLive("s02", false);
      expect(checks).toHaveLength(2);
    });

    it("a healthy read from the Cell clears it", async () => {
      cells(new Set());
      await loadCellMap();
      noteCellLive("s02", false);
      noteAccountRead("10", undefined, false, "onlyfans");
      noteCellLive("s02", false);
      expect(checks).toHaveLength(2);
    });
  });

  it("a Cell's 401 (actor) after the paint deadline is not a down Cell", async () => {
    vi.useFakeTimers();
    cells(new Set());
    const hook = renderHook(() => useDownCells());
    const m = await loadCellMap();
    const pending = askCells(m, ["30"], undefined, ({ signal }) => new Promise((_, reject) => {
      signal.addEventListener("abort", () => reject(new RelayError(401, { detail: { error: "actor_missing" } })));
    }));
    await act(() => vi.advanceTimersByTimeAsync(4_000));
    await act(() => pending);
    expect(hook.result.current).toEqual([]);
  });

  it("only the down Cell is probed via /livez?cell= with backoff until ready, then listeners hear once", async () => {
    vi.useFakeTimers();
    const down = new Set(["s03"]);
    cells(down);
    const livez = vi.fn(async (url: string) => {
      const cell = new URL(url, "http://x").searchParams.get("cell")!;
      return Response.json({ cell, ready: !down.has(cell) });
    });
    vi.stubGlobal("fetch", livez);
    const up = vi.fn();
    const off = onCellsUp(up);
    const hook = renderHook(() => useDownCells());
    await act(() => acrossCells("/x", merge, { exclude: true }));
    const probes = () => livez.mock.calls.map(([u]) => u);
    await act(() => vi.advanceTimersByTimeAsync(2_000));
    expect(probes()).toEqual(["/livez?cell=s03"]);
    await act(() => vi.advanceTimersByTimeAsync(4_000));
    expect(probes()).toEqual(["/livez?cell=s03", "/livez?cell=s03"]);
    expect(hook.result.current).toHaveLength(1);
    down.clear();
    await act(() => vi.advanceTimersByTimeAsync(7_999));
    expect(probes()).toHaveLength(2);
    await act(() => vi.advanceTimersByTimeAsync(1));
    expect(probes()).toHaveLength(3);
    expect(hook.result.current).toEqual([]);
    expect(up).toHaveBeenCalledTimes(1);
    await act(() => vi.advanceTimersByTimeAsync(10_000));
    expect(probes()).toHaveLength(3);
    off();
  });

  it("failed health reads preserve down state and distinguish other failures", async () => {
    const get = cells(new Set(["s03"]));
    const hook = renderHook(() => useDownCells());
    await act(() => acrossCells("/x", merge, { exclude: true }));
    get.mockImplementation((async (path: string, ctx?: { cellId?: string }) => {
      if (path === "/auth/cells") return MAP;
      throw new RelayError(ctx?.cellId === "s03" ? 502 : 403, null);
    }) as typeof relay.get);
    const got = await act(() => eachCellSettled((cellId) => relay.get("/health", { cellId })));
    expect(got).toMatchObject([{ cell: "s02", ok: false, down: false }, { cell: "s03", ok: false, down: true }]);
    expect(hook.result.current.map(({ cell }) => cell)).toEqual(["s03"]);
  });

  it("roster paint timeout excludes a slow Cell without marking it down", async () => {
    vi.useFakeTimers();
    cells(new Set());
    const hook = renderHook(() => useDownCells());
    const read = (cell: string, signal?: AbortSignal) =>
      cell === "s02" ? Promise.resolve(cell) : new Promise<string>((_, reject) => {
        signal?.addEventListener("abort", () => reject(signal.reason));
      });
    const pending = eachCell(read, { exclude: true });
    await act(() => vi.advanceTimersByTimeAsync(4_000));
    const got = await act(() => pending);
    expect(got).toEqual(["s02"]);
    expect(hook.result.current).toEqual([]);
  });

  it("the paint cutoff never marks a slow Cell down or fires recovery", async () => {
    vi.useFakeTimers();
    cells(new Set());
    const m = await loadCellMap();
    const hook = renderHook(() => useDownCells());
    const up = vi.fn();
    const off = onCellsUp(up);
    const late = vi.fn();
    const read = askCells(m, ["30"], undefined, async () => {
      await new Promise((resolve) => setTimeout(resolve, 1500));
      return { value: 1, partial: [] };
    }, { greyAfterMs: 1000, onLate: late });
    await act(() => vi.advanceTimersByTimeAsync(1000));
    expect(await read).toEqual([]);
    expect(hook.result.current).toEqual([]);
    await act(() => vi.advanceTimersByTimeAsync(500));
    expect(late).toHaveBeenCalledOnce();
    expect(up).not.toHaveBeenCalled();
    off();
  });

  it("banner only when every Cell the chatter uses is down", async () => {
    const down = new Set(["s03"]);
    cells(down);
    vi.stubGlobal("fetch", vi.fn(async () => Response.json({ cell: "s03", ready: false })));
    const hook = renderHook(() => useCellsUpdating());
    await act(() => acrossCells("/x", merge, { exclude: true }));
    expect(hook.result.current).toBe(false);
    down.add("s02");
    await act(() => eachCellSettled((cellId) => relay.get("/x", { cellId })));
    expect(hook.result.current).toBe(true);
  });

  it("Retry probes now", async () => {
    const down = new Set(["s03"]);
    cells(down);
    const hook = renderHook(() => useDownCells());
    await act(() => acrossCells("/x", merge, { exclude: true }));
    down.clear();
    vi.stubGlobal("fetch", vi.fn(async () => Response.json({ cell: "s03", ready: true })));
    await act(async () => { retryDownCells(); await new Promise((r) => setTimeout(r, 0)); });
    expect(hook.result.current).toEqual([]);
  });
});

describe("updating banner (useUpdatingBanner)", () => {
  let until = 0;
  afterEach(() => { resetRelayUpdating(); dispatchDeployNotice({ type: "expire", until }); });
  const closedCountdown = () => {
    until = Date.now() + 60_000;
    dispatchDeployNotice({ type: "announce", until, expires: until + 600_000, total: 60_000, now: Date.now() });
    dispatchDeployNotice({ type: "ok" });
  };
  const relayDown = async () => {
    vi.stubGlobal("fetch", vi.fn(async () => { throw new TypeError("Failed to fetch"); }));
    await act(async () => { relayUnreachable(); await new Promise((r) => setTimeout(r, 0)); });
  };

  it("Cell mode: one Cell down -> no banner; every Cell down -> banner", async () => {
    const down = new Set(["s03"]);
    cells(down);
    vi.stubGlobal("fetch", vi.fn(async () => Response.json({ cell: "s03", ready: false })));
    const hook = renderHook(() => useUpdatingBanner());
    await act(() => acrossCells("/x", merge, { exclude: true }));
    expect(hook.result.current).toBe(false);
    down.add("s02");
    await act(() => eachCellSettled((cellId) => relay.get("/x", { cellId })));
    expect(hook.result.current).toBe(true);
  });

  it("Cell mode: a closed deploy countdown with every Cell healthy -> no banner", async () => {
    cells(new Set());
    await loadCellMap();
    const hook = renderHook(() => useUpdatingBanner());
    act(closedCountdown);
    expect(hook.result.current).toBe(false);
  });

  it("Cell mode, map not loaded: a Control-only outage -> no banner", async () => {
    const hook = renderHook(() => useUpdatingBanner());
    await relayDown();
    expect(hook.result.current).toBe(false);
  });

  it.each([["closed deploy countdown", async () => { act(closedCountdown); }], ["relay down", relayDown]])(
    "single relay (no Cells): %s -> banner", async (_n, cause) => {
      meta.remove();
      resetCellFlagForTests();
      const hook = renderHook(() => useUpdatingBanner());
      await cause();
      expect(hook.result.current).toBe(true);
    });
});

describe("slow Control is not a down Cell", () => {
  let renewed = false;
  let fetched: string[] = [];
  let notLive = new Set<string>();
  beforeEach(async () => {
    vi.useFakeTimers();
    renewed = false;
    fetched = [];
    notLive = new Set();
    vi.spyOn(AbortSignal, "timeout").mockImplementation((ms) => {
      const c = new AbortController();
      setTimeout(() => c.abort(new DOMException("timed out", "TimeoutError")), ms);
      return c.signal;
    });
    (await import("./actorRenew")).resetActorRenewal();
  });
  afterEach(async () => { (await import("./actorRenew")).resetActorRenewal(); });

  type Control = { actorMs?: number; cellsMs?: number; refused?: boolean; staleOn?: string[]; hangOn?: string[] };
  function control({ actorMs = 6_000, cellsMs = 0, refused = false, staleOn = ["s02", "s03"], hangOn = [] }: Control = {}) {
    vi.stubGlobal("fetch", vi.fn((url: string, init?: RequestInit) => {
      fetched.push(url.split("?")[0]);
      const after = (ms: number, answer: () => Response) => new Promise<Response>((resolve, reject) => {
        const t = setTimeout(() => resolve(answer()), ms);
        init?.signal?.addEventListener("abort", () => { clearTimeout(t); reject(init.signal!.reason); }, { once: true });
      });
      if (url === "/auth/actor") return after(actorMs, () => { renewed = true; return new Response(null, { status: 204 }); });
      if (url === "/auth/cells") return after(cellsMs, () => Response.json(MAP));
      if (url.startsWith("/livez")) {
        const cell = new URL(url, "http://x").searchParams.get("cell")!;
        return Promise.resolve(Response.json({ cell, ready: !notLive.has(cell) }));
      }
      const cell = new Headers(init?.headers).get("X-Cell-Id") ?? "";
      if (refused) return Promise.reject(new TypeError("Failed to fetch"));
      if (!renewed && staleOn.includes(cell)) return Promise.resolve(Response.json({ detail: { error: "actor_stale" } }, { status: 401 }));
      if (hangOn.includes(cell)) return after(60_000, () => Response.json({ chats: [] }));
      return Promise.resolve(Response.json({ chats: [cell] }));
    }));
  }

  async function mapNow() {
    const m = loadCellMap();
    await act(() => vi.advanceTimersByTimeAsync(0));
    return m;
  }

  const inbox = (m: CellMap) => askCells(m, ["30"], undefined, async ({ cell, accounts, signal }) =>
    ({ value: await cellBundle(m, cell, accounts, 0, signal), partial: [] }));

  function watch() {
    const ups = vi.fn();
    const off = onCellsUp(ups);
    let everDown = false;
    let everGrey = false;
    const hook = renderHook(() => {
      const d = useDownCells();
      const g = useInboxCellStatus(undefined).grey;
      if (d.length) everDown = true;
      if (g.size) everGrey = true;
      return d;
    });
    return { ups, everDown: () => everDown, everGrey: () => everGrey, hook, stop: () => { off(); hook.unmount(); } };
  }

  it("a 6 s pass renewal while the Cell's reads are healthy: no Cell down, no up burst, never grey, the inbox fills after the renewal", async () => {
    control();
    const m = await mapNow();
    const w = watch();
    const read = inbox(m);
    await act(() => vi.advanceTimersByTimeAsync(10_000));
    expect(await read).toMatchObject([{ cell: "s03", ok: true, value: { chats: ["s03"] } }]);
    expect(fetched).toContain("/auth/actor");
    expect(w.ups).not.toHaveBeenCalled();
    expect(w.everDown()).toBe(false);
    expect(w.everGrey()).toBe(false);
    expect(controlWaitsHeld()).toBe(0);
    w.stop();
  });

  it("Cell s02 renewing does not hide Cell s03 hanging with a valid pass", async () => {
    control({ staleOn: ["s02"], hangOn: ["s03"] });
    notLive.add("s03");
    const m = await mapNow();
    const w = watch();
    const read = inbox(m);
    await act(() => vi.advanceTimersByTimeAsync(100));
    const renewing = cellBundle(m, "s02", ["10"], 0, AbortSignal.timeout(10_000)).catch(() => {});
    await act(() => vi.advanceTimersByTimeAsync(3_900));
    expect(renewed).toBe(false);
    expect(w.hook.result.current.map((d) => d.cell)).toEqual(["s03"]);
    await act(() => vi.advanceTimersByTimeAsync(6_000));
    await read;
    await renewing;
    w.stop();
  });

  it("a renewal that ended before the read timed out still excuses the Cell (watch taken at read start)", async () => {
    control({ actorMs: 3_000, hangOn: ["s03"] });
    notLive.add("s03");
    const m = await mapNow();
    const w = watch();
    const renewing = controlWatch([accountWaitKey("30")]);
    const read = relay.get("/api/of/v2/chats", { cellId: "s03", accountId: "30" }, AbortSignal.timeout(5_000)).catch((e: unknown) => e);
    await act(() => vi.advanceTimersByTimeAsync(5_000));
    const err = await read;
    act(() => noteAccountRead("30", err, renewing.waited()));
    renewing.end();
    expect(controlWaitsHeld()).toBe(0);
    await act(() => vi.advanceTimersByTimeAsync(1_000));
    expect(w.everDown()).toBe(false);
    expect(m.accounts).toHaveLength(3);
    w.stop();
  });

  it.each([
    ["/livez ready: no Cell down, no up burst", false, []],
    ["/livez not ready: Cell down", true, ["s03"]],
  ])("a read timing out with a valid pass in hand is checked against /livez: %s", async (_n, dead, want) => {
    control({ hangOn: ["s03"] });
    renewed = true;
    if (dead) notLive.add("s03");
    const m = await mapNow();
    const w = watch();
    const read = askCells(m, ["30"], undefined, ({ signal }) => new Promise<never>((_, reject) => {
      signal.addEventListener("abort", () => reject(signal.reason));
    }));
    await act(() => vi.advanceTimersByTimeAsync(3_500));
    await read;
    await act(() => vi.advanceTimersByTimeAsync(100));
    expect(w.hook.result.current.map((d) => d.cell)).toEqual(want);
    expect(w.ups).not.toHaveBeenCalled();
    w.stop();
  });

  it("/auth/cells slower than 3.5 s: the old map stays, one retry, no grey", async () => {
    control();
    const m = await mapNow();
    const grey = renderHook(() => useInboxCellStatus(undefined).grey);
    await act(() => vi.advanceTimersByTimeAsync(1_000));
    control({ cellsMs: 6_000 });
    fetched = [];
    await act(async () => {
      const refresh = refreshCellMap().catch((e: unknown) => e);
      await vi.advanceTimersByTimeAsync(3_500);
      expect((await refresh as Error).name).toBe("TimeoutError");
    });
    expect(currentCellMap()).toBe(m);
    expect(grey.result.current.size).toBe(0);
    await act(() => vi.advanceTimersByTimeAsync(9_999));
    expect(fetched.filter((u) => u === "/auth/cells")).toHaveLength(1);
    await act(() => vi.advanceTimersByTimeAsync(1));
    expect(fetched.filter((u) => u === "/auth/cells")).toHaveLength(2);
    expect(currentCellMap()).toBe(m);
    expect(grey.result.current.size).toBe(0);
    grey.unmount();
  });

  it("a Cell refusing connections is still marked down", async () => {
    control({ refused: true });
    const m = await mapNow();
    const w = watch();
    await act(() => inbox(m));
    expect(w.hook.result.current.map((d) => d.cell)).toEqual(["s03"]);
    w.stop();
  });
});
