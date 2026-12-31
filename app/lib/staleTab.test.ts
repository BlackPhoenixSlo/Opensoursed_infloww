import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { readChatDraft, writeChatDraft } from "@/lib/chatDrafts";
import { dispatchDeployNotice } from "@/lib/deployNotice";
import { setPerfIdentity } from "@/lib/perfIdentity";
import { RELOAD_CAUSE_KEY } from "@/lib/reloadCause";
import { clearSendStash, sendStash } from "@/lib/sendStash";
import {
  holdDraftExtras, holdStaleReload, reloadHeld, STALE_CHECK_MS, STALE_FETCH_GAP_MS, STALE_INPUT_IDLE_MS, STALE_RELOAD_GAP_MS, STALE_WRITE_IDLE_MS,
  staleVerdict, watchStaleBuild, type LiveBuild, type StaleInput,
} from "@/lib/staleTab";
import { postLease, VIEW_LEASE_RENEW_MS } from "@/lib/viewLease";
import { leaseBody, nextSend, startLease, viewLeaseReducer, type ViewLeaseState } from "@/lib/viewLeaseState";

vi.mock("@/lib/deployNotice", async (orig) => ({ ...await orig<typeof import("@/lib/deployNotice")>(), dispatchDeployNotice: vi.fn() }));

const NOW = Date.UTC(2026, 11, 12);
const A = (NOW - 3_600_000).toString(36);
const B = NOW.toString(36);
const base: StaleInput = {
  mine: A, live: B, enabled: true, hidden: true, held: false, dialog: false, reloaded: { ids: [], at: null }, now: NOW,
  route: true, writeIdleMs: STALE_WRITE_IDLE_MS, stash: false, draftExtras: false, inputIdleMs: STALE_INPUT_IDLE_MS,
};

describe("staleVerdict", () => {
  it.each([
    ["hidden, idle, newer build → reload", {}, "reload"],
    ["build unchanged → none", { live: A }, "none"],
    ["live id unknown → none", { live: null }, "none"],
    ["own build id unknown → none", { mine: undefined }, "none"],
    ["live OLDER than mine (mixed roll: tab on B asks a container on A) → none", { mine: B, live: A }, "none"],
    ["live id not a build timestamp → none", { live: "slopbuildb" }, "none"],
    ["own id not a build timestamp → none", { mine: "dev" }, "none"],
    ["live id over a week in the future → none", { live: (NOW + 8 * 86_400_000).toString(36) }, "none"],
    ["visible tab → banner", { hidden: false }, "banner"],
    ["route not on the auto-reload list → banner", { route: false }, "banner"],
    ["relay write in flight → banner", { writeIdleMs: 0 }, "banner"],
    ["relay write finished under 60 s ago → banner", { writeIdleMs: STALE_WRITE_IDLE_MS - 1 }, "banner"],
    ["failed/unsent/retrying send in the stash → banner", { stash: true }, "banner"],
    ["a Composer draft holds more than text → banner", { draftExtras: true }, "banner"],
    ["user input under 5 min ago → banner", { inputIdleMs: STALE_INPUT_IDLE_MS - 1 }, "banner"],
    ["pending send or trailing GIF → banner", { held: true }, "banner"],
    ["open dialog → banner", { dialog: true }, "banner"],
    ["already reloaded for this build id → banner", { reloaded: { ids: [B], at: 0 } }, "banner"],
    ["last stale reload under the gap ago, other id → banner", { reloaded: { ids: ["x"], at: NOW - STALE_RELOAD_GAP_MS + 1 } }, "banner"],
    ["last stale reload a full gap ago, other id → reload", { reloaded: { ids: ["x"], at: NOW - STALE_RELOAD_GAP_MS } }, "reload"],
    ["server kill switch off → banner", { enabled: false }, "banner"],
  ] as const)("%s", (_, over, want) => {
    expect(staleVerdict({ ...base, ...over })).toBe(want);
  });
});

describe("watchStaleBuild", () => {
  let vis: DocumentVisibilityState = "visible";
  const dispatch = vi.mocked(dispatchDeployNotice);
  const on = (id: string): LiveBuild => ({ id, staleReload: true });
  const IDLE_AT = 0.5;
  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(NOW);
    Object.defineProperty(document, "visibilityState", { configurable: true, get: () => vis });
    sessionStorage.clear();
    localStorage.clear();
    clearSendStash();
    dispatch.mockClear();
    vis = "visible";
  });
  afterEach(() => {
    vi.restoreAllMocks();
    vi.useRealTimers();
    document.body.innerHTML = "";
    history.replaceState(null, "", "/");
  });
  const show = async (v: DocumentVisibilityState) => {
    vis = v;
    document.dispatchEvent(new Event("visibilitychange"));
    await vi.advanceTimersByTimeAsync(0);
  };
  const firstCheck = () => vi.advanceTimersByTimeAsync(STALE_CHECK_MS * IDLE_AT);

  it("the first check waits for 5 min without input, so IDLE_AT lands exactly on the idle line", () => {
    expect(STALE_CHECK_MS * IDLE_AT).toBe(STALE_INPUT_IDLE_MS);
  });

  it("a tab coming back visible on an old build gets the banner once, not a reload", async () => {
    const reload = vi.fn();
    const stop = watchStaleBuild({ live: async () => on(B), mine: A, reload, random: () => IDLE_AT });
    await show("hidden");
    await show("visible");
    vi.advanceTimersByTime(STALE_FETCH_GAP_MS);
    await show("visible");
    stop();
    expect(reload).not.toHaveBeenCalled();
    expect(dispatch).toHaveBeenCalledTimes(1);
    expect(dispatch.mock.calls[0][0]).toMatchObject({ type: "stale" });
  });

  it("a hidden idle tab on a chat page reloads once per build id on the jittered timer, draft flushed, cause stale_build", async () => {
    const reload = vi.fn();
    vis = "hidden";
    history.replaceState(null, "", "/messages-pro/acc/7");
    setPerfIdentity("chatter", "c1");
    writeChatDraft("acc", 7 as never, "half typed");
    const live = vi.fn(async () => on(B));
    const stop = watchStaleBuild({ live, mine: A, reload, random: () => IDLE_AT });
    await vi.advanceTimersByTimeAsync(STALE_CHECK_MS * IDLE_AT - 1);
    expect(live).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1);
    expect(reload).toHaveBeenCalledTimes(1);
    expect(sessionStorage.getItem(RELOAD_CAUSE_KEY)).toMatch(/^stale_build@/);
    expect(readChatDraft("acc", 7 as never)).toBe("half typed");
    expect([...Array(sessionStorage.length)].map((_, i) => sessionStorage.key(i)).some((k) => k?.startsWith("mp:draft:"))).toBe(true);
    stop();
  });

  it.each(["/vault-pro", "/analytics/chat-export", "/analytics/message-dashboard"])("a hidden tab off the chat pages (%s) only gets the banner", async (path) => {
    const reload = vi.fn();
    vis = "hidden";
    history.replaceState(null, "", path);
    const stop = watchStaleBuild({ live: async () => on(B), mine: A, reload, random: () => IDLE_AT });
    await firstCheck();
    stop();
    expect(reload).not.toHaveBeenCalled();
    expect(dispatch).toHaveBeenCalledTimes(1);
  });

  it("a hidden idle /group tab reloads like a chat page, its pane drafts flushed", async () => {
    const reload = vi.fn();
    vis = "hidden";
    history.replaceState(null, "", "/group?slots=acc:7");
    setPerfIdentity("chatter", "c1");
    writeChatDraft("acc", 7 as never, "pane text");
    const stop = watchStaleBuild({ live: async () => on(B), mine: A, reload, random: () => IDLE_AT });
    await firstCheck();
    stop();
    expect(reload).toHaveBeenCalledTimes(1);
    expect([...Array(sessionStorage.length)].map((_, i) => sessionStorage.key(i)).some((k) => k?.startsWith("mp:draft:"))).toBe(true);
  });

  it("recent key input blocks the reload; once the tab sits 5 min without input the next tick re-asks the server once, then reloads", async () => {
    const reload = vi.fn();
    vis = "hidden";
    const live = vi.fn(async () => on(B));
    const stop = watchStaleBuild({ live, mine: A, reload, random: () => IDLE_AT });
    await vi.advanceTimersByTimeAsync(STALE_CHECK_MS * IDLE_AT - 1000);
    window.dispatchEvent(new KeyboardEvent("keydown"));
    await vi.advanceTimersByTimeAsync(1000);
    expect(reload).not.toHaveBeenCalled();
    expect(dispatch).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(STALE_CHECK_MS * 1.2);
    expect(reload).toHaveBeenCalledTimes(1);
    expect(live).toHaveBeenCalledTimes(2);
    stop();
  });

  it.each([
    ["a failed send in the stash", () => {
      sendStash.set(1, { input: { text: "x" }, opId: "o", files: [] });
      return () => clearSendStash();
    }],
    ["a draft with more than text", () => holdDraftExtras()],
    ["a pending send or trailing GIF", () => holdStaleReload()],
    ["an open dialog", () => {
      document.body.innerHTML = '<div role="dialog"></div>';
      return () => {};
    }],
  ])("%s keeps a hidden idle tab from reloading: banner instead", async (_, setup) => {
    const reload = vi.fn();
    vis = "hidden";
    const release = setup();
    const stop = watchStaleBuild({ live: async () => on(B), mine: A, reload, random: () => IDLE_AT });
    await firstCheck();
    release();
    stop();
    expect(reload).not.toHaveBeenCalled();
    expect(dispatch).toHaveBeenCalledTimes(1);
  });

  it("a tab on the newer build asking a container still on the older one does nothing", async () => {
    const reload = vi.fn();
    vis = "hidden";
    const stop = watchStaleBuild({ live: async () => on(A), mine: B, reload, random: () => IDLE_AT });
    await firstCheck();
    await show("visible");
    stop();
    expect(reload).not.toHaveBeenCalled();
    expect(dispatch).not.toHaveBeenCalled();
  });

  it("a reload that lands on the old build again (old container answered) does not loop: banner after that", async () => {
    const reload = vi.fn();
    vis = "hidden";
    for (let i = 0; i < 3; i++) {
      localStorage.clear();
      const stop = watchStaleBuild({ live: async () => on(B), mine: A, reload, random: () => IDLE_AT });
      await firstCheck();
      stop();
      vi.setSystemTime(Date.now() + 2 * STALE_RELOAD_GAP_MS);
    }
    expect(reload).toHaveBeenCalledTimes(1);
    expect(dispatch).toHaveBeenCalledTimes(2);
  });

  it.each([
    ["throws", () => { throw new DOMException("blocked", "SecurityError"); }],
    ["silently drops the write", () => {}],
  ])("sessionStorage that %s: no reload (the once-per-id rule can't be kept), banner instead", async (_, setItem) => {
    const spy = vi.spyOn(Storage.prototype, "setItem").mockImplementation(setItem);
    const reload = vi.fn();
    vis = "hidden";
    const stop = watchStaleBuild({ live: async () => on(B), mine: A, reload, random: () => IDLE_AT });
    await firstCheck();
    stop();
    spy.mockRestore();
    expect(reload).not.toHaveBeenCalled();
    expect(dispatch).toHaveBeenCalledTimes(1);
  });

  it("the idle overlay is not a dialog that blocks the reload", async () => {
    const reload = vi.fn();
    vis = "hidden";
    document.body.innerHTML = '<div data-idle-overlay><div role="dialog"></div></div>';
    const stop = watchStaleBuild({ live: async () => on(B), mine: A, reload, random: () => IDLE_AT });
    await firstCheck();
    stop();
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it("kill switch: the server answering staleReload false only shows the banner", async () => {
    const reload = vi.fn();
    vis = "hidden";
    const stop = watchStaleBuild({ live: async () => ({ id: B, staleReload: false }), mine: A, reload, random: () => IDLE_AT });
    await firstCheck();
    stop();
    expect(reload).not.toHaveBeenCalled();
    expect(dispatch).toHaveBeenCalledTimes(1);
  });

  it("a tab flagged before the kill switch is flipped off re-reads the switch before reloading: no reload", async () => {
    const reload = vi.fn();
    let enabled = true;
    const live = vi.fn(async () => ({ id: B, staleReload: enabled }));
    const stop = watchStaleBuild({ live, mine: A, reload, random: () => IDLE_AT });
    await show("visible");
    expect(dispatch).toHaveBeenCalledTimes(1);
    enabled = false;
    vis = "hidden";
    await vi.advanceTimersByTimeAsync(STALE_CHECK_MS * 1.2);
    stop();
    expect(live).toHaveBeenCalledTimes(2);
    expect(reload).not.toHaveBeenCalled();
  });

  it("an unchanged build does nothing", async () => {
    const reload = vi.fn();
    vis = "hidden";
    const stop = watchStaleBuild({ live: async () => on(A), mine: A, reload, random: () => IDLE_AT });
    await firstCheck();
    vi.advanceTimersByTime(STALE_FETCH_GAP_MS);
    await show("visible");
    stop();
    expect(reload).not.toHaveBeenCalled();
    expect(dispatch).not.toHaveBeenCalled();
  });

  it("visibility spam asks the server at most once per 60 s", async () => {
    const live = vi.fn(async () => on(A));
    const stop = watchStaleBuild({ live, mine: A, reload: vi.fn(), random: () => IDLE_AT });
    for (let i = 0; i < 10; i++) { await show("hidden"); await show("visible"); }
    expect(live).toHaveBeenCalledTimes(1);
    vi.advanceTimersByTime(STALE_FETCH_GAP_MS);
    await show("visible");
    expect(live).toHaveBeenCalledTimes(2);
    stop();
  });

  it("NLW2: ten tab switches inside 60 s read storage once, whoever asked the server", async () => {
    writeChatDraft("acc", 7 as never, "");
    const get = vi.spyOn(Storage.prototype, "getItem");
    for (const asker of ["this tab", "another tab"]) {
      get.mockClear();
      const live = vi.fn(async () => on(A));
      const stop = watchStaleBuild({ live, mine: A, reload: vi.fn(), random: () => IDLE_AT });
      for (let i = 0; i < 10; i++) { await show("hidden"); await show("visible"); }
      stop();
      expect(live).toHaveBeenCalledTimes(asker === "this tab" ? 1 : 0);
      expect(get.mock.calls.map(([k]) => k)).toEqual(["chatterly:live-build"]);
    }
  });

  it("one window's answer serves the other tabs for 60 s (shared stamp)", async () => {
    const one = vi.fn(async () => on(A));
    const two = vi.fn(async () => on(A));
    const stopOne = watchStaleBuild({ live: one, mine: A, reload: vi.fn(), random: () => IDLE_AT });
    await show("visible");
    stopOne();
    vi.advanceTimersByTime(STALE_FETCH_GAP_MS - 1);
    const stopTwo = watchStaleBuild({ live: two, mine: A, reload: vi.fn(), random: () => IDLE_AT });
    await show("visible");
    stopTwo();
    expect(one).toHaveBeenCalledTimes(1);
    expect(two).not.toHaveBeenCalled();
  });

  it("once a newer build is flagged the tab stops asking", async () => {
    const live = vi.fn(async () => on(B));
    const stop = watchStaleBuild({ live, mine: A, reload: vi.fn(), random: () => IDLE_AT });
    await show("visible");
    for (let i = 0; i < 3; i++) {
      vi.advanceTimersByTime(STALE_FETCH_GAP_MS);
      await show("visible");
    }
    await vi.advanceTimersByTimeAsync(3 * STALE_CHECK_MS);
    stop();
    expect(live).toHaveBeenCalledTimes(1);
    expect(dispatch).toHaveBeenCalledTimes(1);
  });

  it("NIZ count guard: skips dialog DOM scans when build matches or tab is visible", async () => {
    const qsa = vi.spyOn(document, "querySelectorAll");
    const stopSame = watchStaleBuild({ live: async () => on(A), mine: A, reload: vi.fn(), random: () => IDLE_AT });
    await firstCheck();
    stopSame();
    expect(qsa).not.toHaveBeenCalled();

    localStorage.clear();
    const stopVisible = watchStaleBuild({ live: async () => on(B), mine: A, reload: vi.fn(), random: () => IDLE_AT });
    await firstCheck();
    stopVisible();
    expect(qsa).not.toHaveBeenCalled();
  });
});

describe("hidden idle tab with a view lease running (ticket 34)", () => {
  let vis: DocumentVisibilityState = "visible";
  const at6min = () => 0.6;
  const MIN = 60_000;
  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(NOW);
    Object.defineProperty(document, "visibilityState", { configurable: true, get: () => vis });
    sessionStorage.clear();
    localStorage.clear();
    clearSendStash();
    vi.mocked(dispatchDeployNotice).mockClear();
    vis = "visible";
    history.replaceState(null, "", "/messages-pro/acc/7");
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    document.body.innerHTML = "";
    history.replaceState(null, "", "/");
  });

  const leaseRunning = () => {
    const fetch = vi.fn(async (url: string, _init?: RequestInit) => new Response(JSON.stringify({ leased: ["acc"], ttl_s: 60, warm: "none" }),
      { headers: { "content-type": "application/json" } }));
    vi.stubGlobal("fetch", fetch);
    let state: ViewLeaseState = { ...startLease(1), ready: true, openSent: true, sources: { selected: ["acc"] } };
    const timer = setInterval(() => {
      if (nextSend(state)) void postLease(leaseBody(state, "t1"), state.opens);
    }, VIEW_LEASE_RENEW_MS);
    const posts = () => fetch.mock.calls.filter(([u]) => String(u).includes("/admin/view-lease")).length;
    return {
      posts,
      hide: () => { vis = "hidden"; state = viewLeaseReducer(state, { type: "Hidden", at: Date.now() }); },
      stop: () => clearInterval(timer),
    };
  };

  it("hidden 6 min idle, lease posting until the hide, newer live build → reload, lease posts stop while hidden", async () => {
    const reload = vi.fn();
    const lease = leaseRunning();
    const stop = watchStaleBuild({ live: async () => ({ id: B, staleReload: true }), mine: A, reload, random: at6min });
    await vi.advanceTimersByTimeAsync(30_000);
    const before = lease.posts();
    lease.hide();
    await vi.advanceTimersByTimeAsync(6 * MIN - 30_000);
    stop();
    lease.stop();
    expect(before).toBeGreaterThan(0);
    expect(lease.posts()).toBe(before);
    expect(reload).toHaveBeenCalledTimes(1);
    expect(sessionStorage.getItem(RELOAD_CAUSE_KEY)).toMatch(/^stale_build@/);
  });

  it("same, but the chatter typed unsent text into the Composer under 5 min ago → no reload, draft kept", async () => {
    const reload = vi.fn();
    const lease = leaseRunning();
    const stop = watchStaleBuild({ live: async () => ({ id: B, staleReload: true }), mine: A, reload, random: at6min });
    await vi.advanceTimersByTimeAsync(30_000);
    lease.hide();
    await vi.advanceTimersByTimeAsync(3 * MIN);
    const box = document.createElement("textarea");
    document.body.append(box);
    box.value = "half typed";
    writeChatDraft("acc", 7 as never, box.value);
    box.dispatchEvent(new KeyboardEvent("keydown", { bubbles: true }));
    await vi.advanceTimersByTimeAsync(3 * MIN - 30_000);
    stop();
    lease.stop();
    expect(reload).not.toHaveBeenCalled();
    expect(vi.mocked(dispatchDeployNotice)).toHaveBeenCalledTimes(1);
    expect(readChatDraft("acc", 7 as never)).toBe("half typed");
  });

  it("visible tab, 6 min idle, lease running → banner only", async () => {
    const reload = vi.fn();
    const lease = leaseRunning();
    const stop = watchStaleBuild({ live: async () => ({ id: B, staleReload: true }), mine: A, reload, random: at6min });
    await vi.advanceTimersByTimeAsync(6 * MIN);
    stop();
    lease.stop();
    expect(lease.posts()).toBeGreaterThan(0);
    expect(reload).not.toHaveBeenCalled();
    expect(vi.mocked(dispatchDeployNotice)).toHaveBeenCalledTimes(1);
  });
});

describe("reloadHeld", () => {
  it.each([
    ["a failed send in the stash", () => {
      sendStash.set(1, { input: { text: "x" }, opId: "o", files: [] });
      return () => clearSendStash();
    }],
    ["a draft with more than text", () => holdDraftExtras()],
    ["a pending send", () => holdStaleReload()],
  ])("%s holds it", (_, setup) => {
    expect(reloadHeld()).toBe(false);
    const release = setup();
    expect(reloadHeld()).toBe(true);
    release();
    expect(reloadHeld()).toBe(false);
  });
});
