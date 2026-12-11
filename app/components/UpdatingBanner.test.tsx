import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, render, screen } from "@testing-library/react";

import { UpdatingBanner } from "@/components/UpdatingBanner";
import { resetVisibleWaitForTests } from "@/hooks/useVisibleWait";
import { resetCellFlagForTests } from "@/lib/cellFlag";
import { perfFgNow, perfLog, perfOpId } from "@/lib/perfLog";
import { relayAnswered, relayUnreachable, resetRelayUpdating } from "@/lib/relayUpdating";

vi.mock("@/lib/perfLog");

const cells = vi.hoisted(() => ({ down: false }));
vi.mock("@/lib/deployNotice", async (importOriginal) => {
  const m = await importOriginal<typeof import("@/lib/deployNotice")>();
  return { ...m, useUpdatingBanner: () => m.useUpdatingBanner() || cells.down };
});

type Row = [string, string, string, Record<string, unknown> | undefined];
const updateRows = () => (vi.mocked(perfLog).mock.calls as Row[])
  .filter((c) => c[1].startsWith("wait.update."))
  .map(([, kind, phase, meta]) => [kind, phase, meta?.fgMs]);

let fg = 0;
beforeEach(() => {
  resetVisibleWaitForTests();
  vi.mocked(perfLog).mockClear();
  fg = 0;
  vi.mocked(perfOpId).mockImplementation((s) => `${s}:1`);
  vi.mocked(perfFgNow).mockImplementation(() => fg);
});
afterEach(() => {
  cleanup(); resetRelayUpdating(); vi.unstubAllGlobals();
  cells.down = false;
  document.querySelector('meta[name="oi-cells"]')?.remove();
  resetCellFlagForTests();
});

describe("UpdatingBanner", () => {
  it("hidden until the relay is confirmed down, gone once it answers", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.reject(new TypeError("Failed to fetch"))));
    render(<UpdatingBanner />);
    expect(screen.queryByRole("status")).toBeNull();
    await act(async () => { relayUnreachable(); await new Promise((r) => setTimeout(r, 0)); });
    expect(screen.getByRole("status").textContent).toContain("is updating — back shortly.");
    fg = 2_000;
    act(() => relayAnswered());
    expect(screen.queryByRole("status")).toBeNull();
    expect(updateRows()).toEqual([["wait.update.unreachable", "start", undefined], ["wait.update.unreachable", "done", 2_000]]);
  });

  it("an unreachable banner inside a hidden pane stores nothing", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.reject(new TypeError("Failed to fetch"))));
    render(<div style={{ display: "none" }}><UpdatingBanner /></div>);
    await act(async () => { relayUnreachable(); await new Promise((r) => setTimeout(r, 0)); });
    act(() => relayAnswered());
    expect(updateRows()).toEqual([]);
  });

  const Pane = ({ hide, fade }: { hide?: boolean; fade?: boolean }) => (
    <div hidden={hide} style={fade ? { opacity: 0 } : undefined}><UpdatingBanner /></div>
  );
  async function goUnreachable() {
    vi.stubGlobal("fetch", vi.fn(() => Promise.reject(new TypeError("Failed to fetch"))));
    await act(async () => { relayUnreachable(); await new Promise((r) => setTimeout(r, 0)); });
  }

  it("revealing a hidden pane starts the span; hiding it ends the span with only the visible dwell", async () => {
    const { rerender, unmount } = render(<Pane hide />);
    await goUnreachable();
    expect(updateRows()).toEqual([]);
    fg = 50;
    await act(async () => { rerender(<Pane />); });
    fg = 150;
    await act(async () => { rerender(<Pane hide />); });
    fg = 1_050;
    unmount();
    expect(updateRows()).toEqual([["wait.update.unreachable", "start", undefined], ["wait.update.unreachable", "done", 100]]);
  });

  it("a class change outside the banner's ancestors does not re-check visibility", async () => {
    const check = vi.fn(() => true);
    Object.defineProperty(HTMLElement.prototype, "checkVisibility", { configurable: true, value: check });
    try {
      render(<><div id="sib" /><div><UpdatingBanner /></div></>);
      await goUnreachable();
      const calls = check.mock.calls.length;
      await act(async () => { document.getElementById("sib")!.className = "busy"; });
      expect(check).toHaveBeenCalledTimes(calls);
      expect(updateRows()).toEqual([["wait.update.unreachable", "start", undefined]]);
    } finally {
      delete (HTMLElement.prototype as { checkVisibility?: unknown }).checkVisibility;
    }
  });

  it("a pane faded to opacity 0 stores nothing", async () => {
    render(<Pane fade />);
    await goUnreachable();
    expect(updateRows()).toEqual([]);
  });

  it("native visibility check counts CSS visibility and opacity, and a pane hidden by layout ends the span", async () => {
    let vis = true;
    const check = vi.fn(() => vis);
    let io: () => void = () => {};
    Object.defineProperty(HTMLElement.prototype, "checkVisibility", { configurable: true, value: check });
    vi.stubGlobal("IntersectionObserver", class { constructor(cb: () => void) { io = cb; } observe() {} disconnect() {} });
    try {
      render(<UpdatingBanner />);
      await goUnreachable();
      expect(check).toHaveBeenCalledWith(expect.objectContaining({ visibilityProperty: true, opacityProperty: true }));
      fg = 300;
      vis = false;
      act(() => io());
      expect(updateRows()).toEqual([["wait.update.unreachable", "start", undefined], ["wait.update.unreachable", "done", 300]]);
    } finally {
      delete (HTMLElement.prototype as { checkVisibility?: unknown }).checkVisibility;
    }
  });

  it("in Cells mode says sends queue and go out when the update ends", () => {
    const meta = document.createElement("meta");
    meta.name = "oi-cells";
    document.head.appendChild(meta);
    cells.down = true;
    render(<UpdatingBanner />);
    const text = screen.getByRole("status").textContent ?? "";
    expect(text).toContain("sends queue and go out when the update ends");
    expect(text).not.toMatch(/may fail/i);
  });
});
