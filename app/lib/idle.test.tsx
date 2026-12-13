import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render } from "@testing-library/react";

import { useIsDesktop } from "@/hooks/useIsDesktop";
import { accountSessionCaptured, onAccountSessionCaptured } from "@/lib/accountSession";
import { onUserInput, USER_INPUT_EVENTS } from "@/lib/idle";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("NIZ count guard: shared global listeners", () => {
  it("onUserInput shares 1 window listener per event type and coalesces rapid pointermove bursts", () => {
    vi.useFakeTimers();
    const addSpy = vi.spyOn(window, "addEventListener");
    const calls = [0, 0, 0, 0];
    const offs = calls.map((_, i) => onUserInput(() => { calls[i] += 1; }));

    for (const ev of USER_INPUT_EVENTS) {
      expect(addSpy.mock.calls.filter(([t]) => t === ev)).toHaveLength(1);
    }

    for (let i = 0; i < 20; i++) window.dispatchEvent(new Event("pointermove"));
    expect(calls).toEqual([1, 1, 1, 1]);

    vi.advanceTimersByTime(300);
    window.dispatchEvent(new Event("pointermove"));
    expect(calls).toEqual([2, 2, 2, 2]);

    window.dispatchEvent(new Event("keydown"));
    window.dispatchEvent(new Event("keydown"));
    expect(calls).toEqual([4, 4, 4, 4]);

    offs.forEach((off) => off());
  });

  it("onAccountSessionCaptured shares 1 window listener across N creators", () => {
    const addSpy = vi.spyOn(window, "addEventListener");
    const hits: string[] = [];
    const offs = Array.from({ length: 8 }, (_, i) => onAccountSessionCaptured(`a${i}`, () => hits.push(`a${i}`)));
    expect(addSpy.mock.calls.filter(([t]) => t === "openinflowwww:account-session-captured")).toHaveLength(1);
    accountSessionCaptured("a3");
    expect(hits).toEqual(["a3"]);
    offs.forEach((off) => off());
  });

  it("onAccountSessionCaptured keeps duplicate callback registrations independent and skips callbacks removed mid-dispatch", () => {
    let calls = 0;
    const same = () => { calls += 1; };
    const off1 = onAccountSessionCaptured("dup", same);
    const off2 = onAccountSessionCaptured("dup", same);
    off1();
    accountSessionCaptured("dup");
    expect(calls).toBe(1);
    off2();

    let secondRan = false;
    let offB: () => void = () => {};
    const offA = onAccountSessionCaptured("mid", () => { offB(); });
    offB = onAccountSessionCaptured("mid", () => { secondRan = true; });
    accountSessionCaptured("mid");
    expect(secondRan).toBe(false);
    offA();
  });

  it("useIsDesktop shares 1 matchMedia listener across N consumers", () => {
    let adds = 0;
    let removes = 0;
    vi.stubGlobal("matchMedia", (q: string) => ({
      matches: true,
      media: q,
      addEventListener: () => { adds += 1; },
      removeEventListener: () => { removes += 1; },
    }));
    function Probe() {
      return <span>{String(useIsDesktop())}</span>;
    }
    const { unmount } = render(<>{Array.from({ length: 8 }, (_, i) => <Probe key={i} />)}</>);
    expect(adds).toBe(1);
    unmount();
    expect(removes).toBe(1);
  });
});
