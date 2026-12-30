import { beforeAll, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";

import { DeployNotice, prePopupMod, updateEpisodeMod } from "@/components/DeployNotice";
import { UpdatingBanner } from "@/components/UpdatingBanner";
import { resetVisibleWaitForTests } from "@/hooks/useVisibleWait";
import { dispatchDeployNotice, fromFrame } from "@/lib/deployNotice";
import { perfFgNow, perfLog, perfOpId } from "@/lib/perfLog";
import { RELOAD_CAUSE_KEY } from "@/lib/reloadCause";
import { relayAnswered, relayUnreachable, resetRelayUpdating } from "@/lib/relayUpdating";

vi.mock("@/lib/perfLog");
const scope = vi.hoisted(() => ({ accountId: null as string | null }));
vi.mock("@/contexts/ScopeContext", async (orig) => ({
  ...(await orig<typeof import("@/contexts/ScopeContext")>()), useScopeAccountId: () => scope.accountId,
}));
vi.mock("@/lib/cellMap", async (orig) => ({
  ...(await orig<typeof import("@/lib/cellMap")>()),
  currentCellMap: () => ({
    actor: "user:u1", grant_gen: 1, placement_gen: 1, cells: ["s01", "s02"], control: "s01",
    accounts: [{ platform: "onlyfans", account_id: "100000002", cell: "s02" }],
  }),
}));

const feed = vi.hoisted(() => ({ notice: (_event: unknown) => {} }));
vi.mock("@/lib/events", () => ({
  eventBus: {
    on: (_type: string, handler: typeof feed.notice) => { feed.notice = handler; return () => {}; },
  },
}));

beforeAll(() => prePopupMod.preload());

it.each([["relay-only", "old"], ["app", "new"]])(
  "%s deploy clears the banner after relay recovery and offers reload only for a new build",
  async (_label, build) => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date(build === "old" ? "2026-12-02T10:00:00Z" : "2026-12-02T10:01:00Z"));
    vi.stubEnv("NEXT_PUBLIC_BUILD_ID", "old");
    const fetchBuild = vi.fn(async (url: string) => {
      if (url === "/livez") return Response.json({}, { status: 503 });
      return Response.json({ id: build });
    });
    vi.stubGlobal("fetch", fetchBuild);
    const until = Date.now() + 5_000;
    try {
      render(<><DeployNotice /><UpdatingBanner /></>);
      const now = Date.now() / 1000;
      act(() => feed.notice({ deploy_notice: { deadline_ts: now + 5, set_at: now, linger_s: 30 } }));
      expect(screen.getByRole("dialog")).toBeVisible();
      fireEvent.click(screen.getByRole("button", { name: "OK" }));
      expect(screen.getByRole("status")).toHaveTextContent(/is updating in/);
      expect(fetchBuild).not.toHaveBeenCalled();
      if (build === "old") {
        await act(async () => { relayUnreachable(); await vi.advanceTimersByTimeAsync(0); });
      }
      await act(async () => { await vi.advanceTimersByTimeAsync(5_000); });
      if (build === "old") {
        expect(document.querySelector("[data-updating-banner]")).toBeVisible();
        act(() => relayAnswered());
      }
      expect(document.querySelector("[data-updating-banner]")).toBeNull();
      expect(fetchBuild).toHaveBeenCalledWith("/api/build-id", expect.anything());
      expect(Boolean(screen.queryByRole("button", { name: "Reload" }))).toBe(build === "new");
      await act(async () => { await vi.advanceTimersByTimeAsync(30_000); });
      if (build === "new") fireEvent.click(screen.getByRole("button", { name: "Close" }));
    } finally {
      cleanup();
      dispatchDeployNotice({ type: "expire", until });
      resetRelayUpdating();
      vi.useRealTimers();
      vi.unstubAllEnvs();
      vi.unstubAllGlobals();
    }
  },
);

type Row = [string, string, string, Record<string, unknown> | undefined];
const updateRows = () => (vi.mocked(perfLog).mock.calls as Row[])
  .filter((c) => c[1].startsWith("wait.update."))
  .map(([opId, kind, phase, meta]) => ({ opId, kind, phase, meta }));

function bootPerf() {
  resetVisibleWaitForTests();
  vi.mocked(perfLog).mockClear();
  let ops = 0;
  let fg = 0;
  vi.mocked(perfOpId).mockImplementation((s) => `${s}:${++ops}`);
  vi.mocked(perfFgNow).mockImplementation(() => fg);
  return { advance: (ms: number) => { fg += ms; } };
}

function announce() {
  const now = Date.now() / 1000;
  const frame = { deploy_notice: { deadline_ts: now + 60, set_at: now, linger_s: 30 } };
  act(() => feed.notice(frame));
  return (fromFrame(frame) as { until: number }).until;
}

it("modal shown then hidden stores one enter and one leave row with dwell, Creator scope and Cell", () => {
  const fg = bootPerf();
  scope.accountId = "100000002";
  let until = 0;
  try {
    render(<DeployNotice />);
    until = announce();
    expect(screen.getByRole("dialog")).toBeVisible();
    fg.advance(1_500);
    fireEvent.click(screen.getByRole("button", { name: "OK" }));
    expect(updateRows()).toEqual([
      { opId: "wait.update.modal:1", kind: "wait.update.modal", phase: "start", meta: { accountId: "100000002", cell: "s02" } },
      { opId: "wait.update.modal:1", kind: "wait.update.modal", phase: "done", meta: { accountId: "100000002", cell: "s02", fgMs: 1_500 } },
    ]);
  } finally {
    cleanup();
    dispatchDeployNotice({ type: "expire", until });
    scope.accountId = null;
  }
});

it.each([[null, null], ["100000009", null]])(
  "scope %j stores Cell %j (never the control Cell); a hidden pane stores nothing", (accountId, cell) => {
    bootPerf();
    scope.accountId = accountId;
    let until = 0;
    try {
      render(<><DeployNotice /><div hidden><UpdatingBanner /></div></>);
      until = announce();
      fireEvent.click(screen.getByRole("button", { name: "OK" }));
      expect(updateRows().map((r) => [r.kind, r.phase, r.meta?.cell, r.meta?.accountId])).toEqual([
        ["wait.update.modal", "start", cell, accountId],
        ["wait.update.modal", "done", cell, accountId],
      ]);
    } finally {
      cleanup();
      dispatchDeployNotice({ type: "expire", until });
      scope.accountId = null;
    }
  },
);

it("done state Reload alone writes the deploy_notice reload cause and stores the leave row first", async () => {
  vi.useFakeTimers();
  vi.stubEnv("NEXT_PUBLIC_BUILD_ID", "old");
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({ id: "new" })));
  const fg = bootPerf();
  sessionStorage.clear();
  const until = Date.now() + 5_000;
  try {
    render(<DeployNotice />);
    const now = Date.now() / 1000;
    act(() => feed.notice({ deploy_notice: { deadline_ts: now + 5, set_at: now, linger_s: 30 } }));
    await act(async () => { await vi.advanceTimersByTimeAsync(5_000); });
    fg.advance(700);
    fireEvent.click(screen.getByRole("button", { name: "Reload" }));
    expect(sessionStorage.getItem(RELOAD_CAUSE_KEY)).toMatch(/^deploy_notice@\d+$/);
    expect(updateRows().filter((r) => r.kind === "wait.update.done").map((r) => [r.phase, r.meta?.fgMs])).toEqual([
      ["start", undefined], ["done", 700],
    ]);
  } finally {
    cleanup();
    dispatchDeployNotice({ type: "expire", until });
    vi.useRealTimers();
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
    sessionStorage.clear();
  }
});

it("a pop-up file that fails to load falls back to the countdown banner without a page reload", async () => {
  vi.resetModules();
  vi.doMock("@/components/DeployPrePopup", () => { throw new Error("chunk gone"); });
  const rejected = vi.fn();
  process.on("unhandledRejection", rejected);
  const fresh = await import("@/components/DeployNotice");
  const banner = await import("@/components/UpdatingBanner");
  const notice = await import("@/lib/deployNotice");
  let until = 0;
  try {
    render(<><fresh.DeployNotice /><banner.UpdatingBanner /></>);
    until = announce();
    expect(await screen.findByRole("status")).toHaveTextContent(/is updating in/);
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(rejected).not.toHaveBeenCalled();
  } finally {
    cleanup();
    notice.dispatchDeployNotice({ type: "expire", until });
    process.off("unhandledRejection", rejected);
    vi.doUnmock("@/components/DeployPrePopup");
    vi.resetModules();
  }
});

async function withPopupFile(gate: Promise<void>, run: (m: {
  DeployNotice: typeof DeployNotice; UpdatingBanner: typeof UpdatingBanner;
}) => Promise<number>) {
  vi.resetModules();
  vi.doMock("@/components/DeployPrePopup", async (orig) => {
    await gate;
    return orig();
  });
  const fresh = await import("@/components/DeployNotice");
  const banner = await import("@/components/UpdatingBanner");
  const notice = await import("@/lib/deployNotice");
  let until = 0;
  try {
    until = await run({ DeployNotice: fresh.DeployNotice, UpdatingBanner: banner.UpdatingBanner });
  } finally {
    cleanup();
    notice.dispatchDeployNotice({ type: "expire", until });
    vi.useRealTimers();
    vi.doUnmock("@/components/DeployPrePopup");
    vi.resetModules();
  }
}

it("a pop-up announced before its file lands shows once the file lands", async () => {
  let land!: () => void;
  await withPopupFile(new Promise((r) => { land = r; }), async (m) => {
    render(<><m.DeployNotice /><m.UpdatingBanner /></>);
    const until = announce();
    expect(screen.queryByRole("dialog")).toBeNull();
    land();
    expect(await screen.findByRole("dialog")).toBeVisible();
    return until;
  });
});

it("a pop-up file that stalls falls back to the countdown banner after 4 s", async () => {
  await withPopupFile(new Promise(() => {}), async (m) => {
    vi.useFakeTimers();
    render(<><m.DeployNotice /><m.UpdatingBanner /></>);
    const until = announce();
    await act(async () => { await vi.advanceTimersByTimeAsync(3_999); });
    expect(screen.queryByRole("status")).toBeNull();
    await act(async () => { await vi.advanceTimersByTimeAsync(1); });
    expect(screen.getByRole("status")).toHaveTextContent(/is updating in/);
    expect(screen.queryByRole("dialog")).toBeNull();
    return until;
  });
});

it("done state Reload calls episodeFlush when useUpdateEpisode is loaded", async () => {
  vi.useFakeTimers();
  vi.stubEnv("NEXT_PUBLIC_BUILD_ID", "old");
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({ id: "new" })));
  const mod = await updateEpisodeMod.preload();
  const flush = vi.spyOn(mod, "episodeFlush");
  const until = Date.now() + 5_000;
  try {
    render(<DeployNotice />);
    const now = Date.now() / 1000;
    act(() => feed.notice({ deploy_notice: { deadline_ts: now + 5, set_at: now, linger_s: 30 } }));
    await act(async () => { await vi.advanceTimersByTimeAsync(5_000); });
    fireEvent.click(screen.getByRole("button", { name: "Reload" }));
    expect(flush).toHaveBeenCalledTimes(1);
  } finally {
    flush.mockRestore();
    cleanup();
    dispatchDeployNotice({ type: "expire", until });
    vi.useRealTimers();
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
    sessionStorage.clear();
  }
});
