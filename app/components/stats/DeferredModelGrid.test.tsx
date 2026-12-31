import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, render, screen } from "@testing-library/react";

const gridSpy = vi.fn(({ from, to }: { from: string | null; to: string | null }) => (
  <div data-testid="mock-per-model-grid" data-from={from ?? ""} data-to={to ?? ""} />
));

vi.mock("@/components/stats/PerModelKpiGrid", () => ({
  default: (props: { from: string | null; to: string | null }) => gridSpy(props),
}));

import { DeferredModelGrid } from "@/components/stats/DeferredModelGrid";

afterEach(() => {
  cleanup();
  gridSpy.mockClear();
  vi.unstubAllGlobals();
});

describe("DeferredModelGrid", () => {
  it("defers mounting PerModelKpiGrid until IntersectionObserver reports near viewport", async () => {
    let cb!: (entries: Array<{ isIntersecting: boolean }>) => void;
    const observe = vi.fn();
    const disconnect = vi.fn();
    class FakeIO {
      constructor(fn: (entries: Array<{ isIntersecting: boolean }>) => void) { cb = fn; }
      observe = observe;
      disconnect = disconnect;
    }
    vi.stubGlobal("IntersectionObserver", FakeIO);

    render(<DeferredModelGrid from="2026-10-01" to="2026-10-31" deferUntilNear />);
    expect(observe).toHaveBeenCalledTimes(1);
    expect(screen.queryByTestId("mock-per-model-grid")).toBeNull();
    expect(gridSpy).not.toHaveBeenCalled();

    await act(async () => {
      cb([{ isIntersecting: false }]);
    });
    expect(screen.queryByTestId("mock-per-model-grid")).toBeNull();

    await act(async () => {
      cb([{ isIntersecting: true }]);
    });
    expect(disconnect).toHaveBeenCalled();
    expect(await screen.findByTestId("mock-per-model-grid")).toHaveAttribute("data-from", "2026-10-01");
  });

  it("starts loading the data as soon as the grid is near, not before", async () => {
    let cb!: (entries: Array<{ isIntersecting: boolean }>) => void;
    class FakeIO {
      constructor(fn: (entries: Array<{ isIntersecting: boolean }>) => void) { cb = fn; }
      observe = vi.fn();
      disconnect = vi.fn();
    }
    vi.stubGlobal("IntersectionObserver", FakeIO);
    vi.resetModules();
    const { DeferredModelGrid: Fresh } = await import("@/components/stats/DeferredModelGrid");
    const onActive = vi.fn(() => { expect(gridSpy).not.toHaveBeenCalled(); });

    render(<Fresh from="2026-10-01" to="2026-10-31" deferUntilNear onActive={onActive} />);
    expect(onActive).not.toHaveBeenCalled();

    await act(async () => { cb([{ isIntersecting: true }]); });
    expect(onActive).toHaveBeenCalledTimes(1);
    expect(await screen.findByTestId("mock-per-model-grid")).toBeInTheDocument();
  });

  it("mounts immediately when IntersectionObserver is unavailable", async () => {
    vi.stubGlobal("IntersectionObserver", undefined);
    render(<DeferredModelGrid from="2026-10-01" to="2026-10-31" deferUntilNear />);
    expect(await screen.findByTestId("mock-per-model-grid")).toHaveAttribute("data-to", "2026-10-31");
  });

  it("mounts immediately when deferUntilNear is false", async () => {
    const observe = vi.fn();
    class FakeIO {
      observe = observe;
      disconnect = vi.fn();
    }
    vi.stubGlobal("IntersectionObserver", FakeIO);
    render(<DeferredModelGrid from="2026-10-01" to="2026-10-31" />);
    expect(observe).not.toHaveBeenCalled();
    expect(await screen.findByTestId("mock-per-model-grid")).toBeInTheDocument();
  });
});
