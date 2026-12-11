import { createElement } from "react";
import { describe, expect, it, vi, type Mock } from "vitest";
import { fireEvent, renderHook, screen, waitFor } from "@testing-library/react";

vi.mock("@/lib/relay", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/lib/relay")>();
  return { ...mod, relay: { ...mod.relay, get: vi.fn(), put: vi.fn() } };
});

import { relay } from "@/lib/relay";
import { renderWithProviders } from "@/test-utils";
import { HumanStyleButton, usePageSave } from "./HumanStyleBlock";

type Edit = { type: "field"; v: number };

function setup({
  pageFailed = false, pending = false, success = false, pageUnsaved = false,
} = {}) {
  const log: string[] = [];
  const m = {
    isPending: pending, isSuccess: success, isError: pageFailed,
    error: pageFailed ? new Error("page boom") : null,
    reset: () => log.push("reset"),
  };
  const { result } = renderHook(() => usePageSave<Edit>(m, pageUnsaved, (a) => log.push(`dispatch:${a.type}`)));
  return { ps: result.current, log };
}

describe("usePageSave edit", () => {
  it.each([
    { name: "no failed save: only dispatches", pageFailed: false, want: ["dispatch:field"] },
    { name: "failed page save: clears it, then dispatches", pageFailed: true, want: ["reset", "dispatch:field"] },
  ])("$name", ({ pageFailed, want }) => {
    const { ps, log } = setup({ pageFailed });
    ps.edit({ type: "field", v: 1 });
    expect(log).toEqual(want);
  });
});

describe("usePageSave save", () => {
  it("records the draft as sent, then runs the page mutate", () => {
    const { ps, log } = setup();
    ps.save(() => log.push("mutate"));
    expect(log).toEqual(["dispatch:saved", "mutate"]);
  });
});

describe("usePageSave verdict", () => {
  it.each([
    { name: "page saved, form clean", o: { success: true }, saved: true, error: null },
    { name: "edit since save", o: { success: true, pageUnsaved: true }, saved: false, error: null },
    { name: "page save failed", o: { pageFailed: true }, saved: false, error: "page boom" },
  ])("$name", ({ o, saved, error }) => {
    const { ps } = setup(o);
    expect(ps.saved).toBe(saved);
    expect(ps.error).toBe(error);
  });
});

describe("HumanStyleButton toggles", () => {
  const KIND = "welcome_chatter_for_info";
  const relayGet = relay.get as unknown as Mock;
  const relayPut = relay.put as unknown as Mock;

  it("saves one toggle at a time and rolls back a failed one", async () => {
    relayGet.mockResolvedValue({ account_id: "a1", config: {}, defaults: { [KIND]: true } });
    const pending: Array<{ resolve: (v: unknown) => void; reject: (e: Error) => void }> = [];
    relayPut.mockImplementation(() => new Promise((resolve, reject) => pending.push({ resolve, reject })));
    renderWithProviders(createElement(HumanStyleButton, { engine: KIND, accountId: "a1" }));
    const open = await screen.findByRole("button", { name: "Human style" });
    await waitFor(() => expect(open).not.toBeDisabled());
    fireEvent.click(open);
    const typos = screen.getByRole("switch", { name: "Realistic typos" });
    const nonNative = screen.getByRole("switch", { name: "Non-native English" });
    fireEvent.click(typos);
    fireEvent.click(nonNative);
    await waitFor(() => expect(relayPut).toHaveBeenCalledTimes(1));
    expect(typos).toHaveAttribute("aria-checked", "true");
    pending[0].reject(new Error("boom"));
    await waitFor(() => expect(relayPut).toHaveBeenCalledTimes(2));
    expect(relayPut.mock.calls[1][1]).toEqual({ account_id: "a1", config: { [`nonnative_${KIND}`]: true } });
    await waitFor(() => expect(typos).toHaveAttribute("aria-checked", "false"));
    expect(nonNative).toHaveAttribute("aria-checked", "true");
  });
});
