import { afterEach, describe, expect, it, vi } from "vitest";
import { act, render, renderHook } from "@testing-library/react";
import { createElement, memo } from "react";

import {
  etaFor,
  hoverPreviewReducer,
  IDLE_HOVER,
  posterCountdownSec,
  POSTER_ETA_SEC,
  scrubCountdownSec,
  SCRUB_FRAMES,
  useHoverPreview,
  useHoverPreviewController,
  useTileHoverState,
  type HoverPreviewController,
  type HoverPreviewAction,
  type HoverPreviewState,
} from "@/hooks/useHoverPreview";
import { routeOf } from "@/lib/cellRoute";

const T0 = 1_000_000;
const enter = (id = 7, durationSec = 30, sid = "s1"): HoverPreviewAction =>
  ({ type: "enter", id, durationSec, url: "https://cdn/v.mp4", sid, now: T0 });
const hovering = (patch: Partial<HoverPreviewState> = {}): HoverPreviewState =>
  ({ ...hoverPreviewReducer(IDLE_HOVER, enter()), ...patch });

describe("etaFor", () => {
  it.each([
    [0, 7], [Number.NaN, 7], [-5, 7], [1, 7], [15, 7], [30, 7], [34, 8],
    [60, 8], [61, 9], [120, 18], [600, 90],
  ])("a %ss video builds in about %ss", (dur, eta) => {
    expect(etaFor(dur)).toBe(eta);
  });
});

describe("countdowns", () => {
  it.each([
    ["idle", IDLE_HOVER, 0, 0],
    ["just committed", hovering(), 7, POSTER_ETA_SEC],
    ["1.5s in", hovering({ now: T0 + 1500 }), 5.5, 1],
    ["past both ETAs", hovering({ now: T0 + 60_000 }), 0, 0],
  ] as const)("%s", (_, s, scrub, poster) => {
    expect(scrubCountdownSec(s)).toBeCloseTo(scrub);
    expect(posterCountdownSec(s)).toBeCloseTo(poster);
  });
});

describe("hoverPreviewReducer", () => {
  const cases: [string, HoverPreviewState, HoverPreviewAction, Partial<HoverPreviewState> | "same"][] = [
    ["enter starts a fresh session at frame 0, loading", IDLE_HOVER, enter(9, 34, "sA"),
      { id: 9, sid: "sA", durationSec: 34, frame: 0, scrub: "loading", posterLoaded: false, posterGrace: false, startedAt: T0, now: T0 }],
    ["enter over another hover resets everything", hovering({ frame: 5, scrub: "ready", posterLoaded: true, posterGrace: true }),
      enter(8, 30, "s2"), { id: 8, sid: "s2", frame: 0, scrub: "loading", posterLoaded: false, posterGrace: false }],
    ["enter keeps a missing duration at 0 and an empty url as null", IDLE_HOVER,
      { type: "enter", id: 1, durationSec: Number.NaN, url: "", sid: "s", now: T0 }, { durationSec: 0, url: null }],
    ["leave ends the hover and resets the cursor", hovering({ frame: 5, scrub: "ready" }), { type: "leave" }, IDLE_HOVER],
    ["leave while idle is a no-op", IDLE_HOVER, { type: "leave" }, "same"],
    ["beat advances the cursor", hovering({ frame: 3 }), { type: "beat" }, { frame: 4 }],
    ["beat wraps after the last frame", hovering({ frame: SCRUB_FRAMES - 1 }), { type: "beat" }, { frame: 0 }],
    ["beat while idle is a no-op", IDLE_HOVER, { type: "beat" }, "same"],
    ["tick moves the clock while a countdown runs", hovering(), { type: "tick", now: T0 + 100 }, { now: T0 + 100 }],
    ["tick stops once nothing counts down", hovering({ scrub: "ready", posterLoaded: true }), { type: "tick", now: T0 + 100 }, "same"],
    ["tick runs the poster ETA after a failed build", hovering({ scrub: "failed" }), { type: "tick", now: T0 + 100 }, { now: T0 + 100 }],
    ["a warm storyboard stops the poster ETA", hovering({ scrub: "ready" }), { type: "tick", now: T0 + 100 }, "same"],
    ["no url (drm): poster ETA ticks", hovering({ url: null }), { type: "tick", now: T0 + 100 }, { now: T0 + 100 }],
    ["no url → no scrub tick once the poster ETA ran out", hovering({ url: null, now: T0 + 3000 }), { type: "tick", now: T0 + 3100 }, "same"],
    ["no url → no scrub tick once the poster painted", hovering({ url: null, posterLoaded: true }), { type: "tick", now: T0 + 100 }, "same"],
    ["tick stops once both countdowns hit 0", hovering({ now: T0 + 60_000 }), { type: "tick", now: T0 + 60_100 }, "same"],
    ["tick while idle is a no-op", IDLE_HOVER, { type: "tick", now: T0 }, "same"],
    ["frame 0 loads: ready on frame 0", hovering({ frame: 6 }), { type: "frameLoaded", sid: "s1", idx: 0 }, { scrub: "ready", frame: 0 }],
    ["any frame loads first: ready on that frame", hovering(), { type: "frameLoaded", sid: "s1", idx: 4 }, { scrub: "ready", frame: 4 }],
    ["a later load after ready keeps the cursor", hovering({ scrub: "ready", frame: 2 }), { type: "frameLoaded", sid: "s1", idx: 9 }, "same"],
    ["a load from an old session is dropped", hovering(), { type: "frameLoaded", sid: "old", idx: 0 }, "same"],
    ["a load while idle is dropped", IDLE_HOVER, { type: "frameLoaded", sid: "s1", idx: 0 }, "same"],
    ["frame 0 errors: failed", hovering(), { type: "frameError", sid: "s1", idx: 0 }, { scrub: "failed" }],
    ["another frame erroring keeps loading", hovering(), { type: "frameError", sid: "s1", idx: 3 }, "same"],
    ["frame 0 erroring after ready keeps ready", hovering({ scrub: "ready" }), { type: "frameError", sid: "s1", idx: 0 }, "same"],
    ["an error from an old session is dropped", hovering(), { type: "frameError", sid: "old", idx: 0 }, "same"],
    ["a frame landing after a frame-0 failure recovers", hovering({ scrub: "failed" }), { type: "frameLoaded", sid: "s1", idx: 5 }, { scrub: "ready", frame: 5 }],
    ["poster lands", hovering(), { type: "posterLoaded", sid: "s1" }, { posterLoaded: true }],
    ["poster from an old session is dropped", hovering(), { type: "posterLoaded", sid: "old" }, "same"],
    ["grace elapses", hovering(), { type: "graceElapsed", sid: "s1" }, { posterGrace: true }],
    ["grace from an old session is dropped", hovering(), { type: "graceElapsed", sid: "old" }, "same"],
  ];
  it.each(cases)("%s", (_, state, action, expected) => {
    const next = hoverPreviewReducer(state, action);
    if (expected === "same") expect(next).toBe(state);
    else expect(next).toMatchObject(expected);
  });
});

const cancels = (f: ReturnType<typeof vi.fn>) =>
  f.mock.calls.map(([u]) => new URL(String(u), "http://x").searchParams.get("sid"));

describe("useHoverPreview", () => {
  afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });

  it("commits after the dwell, cancels the build on leave, and a brush-past never commits", () => {
    vi.useFakeTimers();
    const fetchMock = vi.fn(() => Promise.resolve(new Response(null)));
    vi.stubGlobal("fetch", fetchMock);
    const { result } = renderHook(() => useHoverPreview(400));

    act(() => result.current.start(1, 30, "https://cdn/a.mp4"));
    act(() => { vi.advanceTimersByTime(399); });
    act(() => result.current.stop());
    act(() => { vi.advanceTimersByTime(1000); });
    expect(result.current.state.id).toBeNull();
    expect(fetchMock).not.toHaveBeenCalled();

    act(() => result.current.start(1, 30, "https://cdn/a.mp4"));
    act(() => { vi.advanceTimersByTime(400); });
    const sid = result.current.state.sid;
    expect(result.current.state.id).toBe(1);
    expect(sid).not.toBe("");
    act(() => { vi.advanceTimersByTime(1200); });
    expect(result.current.state.frame).toBe(2);
    expect(result.current.state.posterGrace).toBe(true);
    expect(scrubCountdownSec(result.current.state)).toBeCloseTo(7 - 1.2);

    act(() => result.current.stop());
    expect(cancels(fetchMock)).toEqual([sid]);
  });

  it("re-hovering another tile cancels the first build exactly once and drops its late frames", () => {
    vi.useFakeTimers();
    const fetchMock = vi.fn(() => Promise.resolve(new Response(null)));
    vi.stubGlobal("fetch", fetchMock);
    const { result } = renderHook(() => useHoverPreview(400));

    act(() => result.current.start(1, 30, "https://cdn/a.mp4"));
    act(() => { vi.advanceTimersByTime(400); });
    const sidA = result.current.state.sid;
    const lateA = result.current.frameProps(0);
    act(() => result.current.start(2, 30, "https://cdn/b.mp4"));
    act(() => { vi.advanceTimersByTime(400); });
    const sidB = result.current.state.sid;
    expect(sidB).not.toBe(sidA);
    expect(cancels(fetchMock)).toEqual([sidA]);

    act(() => lateA.onLoad());
    expect(result.current.state.scrub).toBe("loading");
    act(() => result.current.frameProps(3).onLoad());
    expect(result.current.state).toMatchObject({ id: 2, scrub: "ready", frame: 3 });

    act(() => result.current.stop());
    expect(cancels(fetchMock)).toEqual([sidA, sidB]);
  });

  it("unmounting during the dwell never commits or fetches", () => {
    vi.useFakeTimers();
    const fetchMock = vi.fn(() => Promise.resolve(new Response(null)));
    vi.stubGlobal("fetch", fetchMock);
    const { result, unmount } = renderHook(() => useHoverPreview(400));
    act(() => result.current.start(1, 30, "https://cdn/a.mp4"));
    act(() => { vi.advanceTimersByTime(200); });
    unmount();
    expect(vi.getTimerCount()).toBe(0);
    act(() => { vi.advanceTimersByTime(1000); });
    expect(result.current.state.id).toBeNull();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("cancels the build when unmounted mid-hover", () => {
    vi.useFakeTimers();
    const fetchMock = vi.fn(() => Promise.resolve(new Response(null)));
    vi.stubGlobal("fetch", fetchMock);
    const { result, unmount } = renderHook(() => useHoverPreview(400));
    act(() => result.current.start(1, 30, "https://cdn/a.mp4"));
    act(() => { vi.advanceTimersByTime(400); });
    const sid = result.current.state.sid;
    unmount();
    expect(cancels(fetchMock)).toEqual([sid]);
  });

  it("the cancel carries the scrub's account_id so the front door routes it to that Creator's Cell", () => {
    vi.useFakeTimers();
    const fetchMock = vi.fn(() => Promise.resolve(new Response(null)));
    vi.stubGlobal("fetch", fetchMock);
    const { result } = renderHook(() => useHoverPreview(400));
    act(() => result.current.start(1, 30, "https://cdn/a.mp4", "221"));
    act(() => { vi.advanceTimersByTime(400); });
    act(() => result.current.stop());
    const url = String((fetchMock.mock.calls[0] as unknown[])[0]);
    expect(new URL(url, "http://x").searchParams.get("account_id")).toBe("221");
    expect(routeOf(url, new Headers(), "POST")).toBe("account");
  });
});

describe("useHoverPreviewController", () => {
  afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });

  it("a hover re-renders only its own tile, never the parent or the other 19", () => {
    vi.useFakeTimers();
    const fetchMock = vi.fn(() => Promise.resolve(new Response(null)));
    vi.stubGlobal("fetch", fetchMock);
    const renders = new Map<number, number>();
    const seen = new Map<number, HoverPreviewState>();
    let parentRenders = 0;
    let ctl: HoverPreviewController | null = null;
    const Tile = memo(function Tile({ hover, id }: { hover: HoverPreviewController; id: number }) {
      const s = useTileHoverState(hover, id);
      renders.set(id, (renders.get(id) ?? 0) + 1);
      seen.set(id, s);
      return null;
    });
    const ids = Array.from({ length: 20 }, (_, i) => i + 1);
    function Grid() {
      parentRenders++;
      const hover = useHoverPreviewController(400);
      ctl = hover;
      return createElement("div", null, ids.map((id) => createElement(Tile, { key: id, hover, id })));
    }
    const { unmount } = render(createElement(Grid));
    const baseline = new Map(renders);
    const parentBase = parentRenders;

    act(() => ctl!.start(1, 30, "https://cdn/a.mp4"));
    act(() => { vi.advanceTimersByTime(400); });
    const sid = seen.get(1)!.sid;
    expect(seen.get(1)).toMatchObject({ id: 1, frame: 0 });
    for (let i = 0; i < 20; i++) act(() => { vi.advanceTimersByTime(100); });

    expect(parentRenders).toBe(parentBase);
    for (const id of ids.slice(1)) expect(renders.get(id)).toBe(baseline.get(id));
    expect(renders.get(1)! - baseline.get(1)!).toBeGreaterThanOrEqual(20);
    expect(seen.get(1)).toMatchObject({ id: 1, frame: 3, posterGrace: true });
    expect(scrubCountdownSec(seen.get(1)!)).toBeCloseTo(7 - 2);

    act(() => ctl!.frameProps("old", 0).onLoad());
    expect(seen.get(1)!.scrub).toBe("loading");
    act(() => ctl!.frameProps(sid, 2).onLoad());
    expect(seen.get(1)).toMatchObject({ scrub: "ready", frame: 2 });

    act(() => ctl!.stop());
    expect(seen.get(1)).toBe(IDLE_HOVER);
    expect(cancels(fetchMock)).toEqual([sid]);
    expect(vi.getTimerCount()).toBe(0);

    act(() => ctl!.start(2, 30, "https://cdn/b.mp4"));
    act(() => { vi.advanceTimersByTime(400); });
    const sid2 = seen.get(2)!.sid;
    expect(seen.get(1)).toBe(IDLE_HOVER);
    unmount();
    expect(cancels(fetchMock)).toEqual([sid, sid2]);
    expect(vi.getTimerCount()).toBe(0);
    expect(parentRenders).toBe(parentBase);
  });

  it("switching tiles notifies only the two tiles involved and cancels the first build", () => {
    vi.useFakeTimers();
    const fetchMock = vi.fn(() => Promise.resolve(new Response(null)));
    vi.stubGlobal("fetch", fetchMock);
    const { result } = renderHook(() => useHoverPreviewController(400));
    const ctl = result.current;
    const hits = { 1: 0, 2: 0, 3: 0 };
    for (const id of [1, 2, 3] as const) ctl.subscribe(id, () => { hits[id]++; });
    act(() => ctl.start(1, 30, "https://cdn/a.mp4"));
    act(() => { vi.advanceTimersByTime(400); });
    const sidA = ctl.getSnapshot(1).sid;
    act(() => ctl.start(2, 30, null));
    act(() => { vi.advanceTimersByTime(400); });
    expect(ctl.getSnapshot(1)).toBe(IDLE_HOVER);
    expect(ctl.getSnapshot(2).id).toBe(2);
    expect(hits[3]).toBe(0);
    expect(hits[1]).toBeGreaterThan(0);
    expect(cancels(fetchMock)).toEqual([sidA]);
    expect(result.current).toBe(ctl);
  });
});
