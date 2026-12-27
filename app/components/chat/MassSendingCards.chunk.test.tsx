import { act, fireEvent, renderHook, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const h = vi.hoisted(() => ({ loads: 0 }));
const CHUNK = "./MassSendingCard";

describe("mass-send card opened by chat_queue_update, with no click", () => {
  const rejections: unknown[] = [];
  const onRej = (e: unknown) => rejections.push(e);
  beforeEach(() => {
    vi.resetModules();
    vi.useFakeTimers();
    h.loads = 0;
    rejections.length = 0;
    process.on("unhandledRejection", onRej);
  });
  afterEach(() => {
    process.off("unhandledRejection", onRej);
    vi.doUnmock(CHUNK);
    vi.useRealTimers();
  });

  async function mount() {
    const { CHUNK_ERROR_BOOT_SCRIPT } = await import("@/lib/chunkReloadScript");
    const { eventBus } = await import("@/lib/events");
    const { perfSnapshot } = await import("@/lib/perfLog");
    const { useDeployNotice } = await import("@/lib/deployNotice");
    const { DeployNotice } = await import("@/components/DeployNotice");
    const { MassSendingCards } = await import("./MassSendingCards");
    const { renderWithProviders } = await import("@/test-utils");
    const handlers: Record<string, (ev: unknown) => void> = {};
    const reload = vi.fn();
    new Function("addEventListener", "location", "sessionStorage", CHUNK_ERROR_BOOT_SCRIPT)(
      (type: string, fn: (ev: unknown) => void) => { handlers[type] = fn; }, { reload }, { getItem: () => null, setItem: () => {} },
    );
    renderWithProviders(<><DeployNotice /><MassSendingCards accountIds={["of-1"]} /></>);
    const settle = () => act(async () => { await vi.advanceTimersByTimeAsync(10_000); });
    await settle();
    return {
      reload,
      settle,
      misses: () => perfSnapshot().filter((e) => e.kind === "chunk.miss").map((e) => e.meta?.module),
      phase: () => renderHook(useDeployNotice).result.current.phase,
      frame: async (id: number) => {
        act(() => eventBus.emit("chat_queue_update", { __account_id: "of-1", chat_queue_update: { id, total: 9 } }));
        await settle();
        rejections.forEach((e) => handlers.unhandledrejection({ reason: (e as Error).cause ?? e }));
      },
    };
  }

  it("a chunk that fails to load never reloads the tab: one chunk.miss row and the reload banner", async () => {
    vi.doMock(CHUNK, () => { h.loads++; throw new Error("Failed to fetch dynamically imported module"); });
    const t = await mount();
    expect(h.loads).toBe(0);
    expect(document.querySelector("[data-deploy-notice]")).toBeNull();
    await t.frame(7);
    await t.frame(8);
    expect(h.loads).toBeGreaterThan(0);
    expect(t.reload).not.toHaveBeenCalled();
    expect(rejections).toEqual([]);
    expect(t.misses()).toEqual(["mass_sending_card"]);
    expect(t.phase()).toBe("done");
    expect(document.querySelector('[data-deploy-notice="done"]')).toHaveTextContent("reload to get the latest version");
    expect(screen.getByRole("button", { name: "Reload" })).toBeInTheDocument();
  });

  it("the card comes back by itself once its chunk loads again, and a closed banner stays closed", async () => {
    let gone = true;
    vi.doMock(CHUNK, () => {
      h.loads++;
      if (gone) throw new Error("Failed to fetch dynamically imported module");
      return { MassSendingCardList: () => <button type="button">Unsend</button> };
    });
    const t = await mount();
    await t.frame(7);
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    const before = h.loads;
    await t.settle();
    await t.settle();
    expect(h.loads).toBeGreaterThan(before);
    expect(document.querySelector("[data-deploy-notice]")).toBeNull();
    expect(screen.queryByRole("button", { name: "Unsend" })).toBeNull();
    gone = false;
    await t.settle();
    await t.settle();
    expect(screen.getByRole("button", { name: "Unsend" })).toBeInTheDocument();
    expect(t.misses()).toEqual(["mass_sending_card"]);
    expect(t.reload).not.toHaveBeenCalled();
    expect(rejections).toEqual([]);
  });

  it("nothing loads before the first frame; the card shows after it, with no banner", async () => {
    vi.doMock(CHUNK, () => { h.loads++; return { MassSendingCardList: () => <p>sending card</p> }; });
    const t = await mount();
    expect(h.loads).toBe(0);
    await t.frame(7);
    expect(h.loads).toBe(1);
    expect(screen.getByText("sending card")).toBeInTheDocument();
    expect(t.misses()).toEqual([]);
    expect(document.querySelector("[data-deploy-notice]")).toBeNull();
  });
});
