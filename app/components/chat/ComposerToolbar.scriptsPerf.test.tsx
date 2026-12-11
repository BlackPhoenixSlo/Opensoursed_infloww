import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
vi.mock("@/contexts/UserContext", async (orig) => ({
  ...(await orig<typeof import("@/contexts/UserContext")>()),
  useOptionalUser: () => ({ user: { user_id: "owner-A" }, loading: false }),
}));
vi.mock("@/contexts/ScopeContext", async (orig) => ({
  ...(await orig<typeof import("@/contexts/ScopeContext")>()),
  useScope: () => ({ accountId: null }),
}));
vi.mock("@/components/shell/useIsChatterOnly", () => ({ useIsChatterOnly: () => false }));
import { QueryClient } from "@tanstack/react-query";

vi.mock("@/lib/relay", async (orig) =>
  (await import("./composerTestHarness")).mockRelayModule(await orig()));
vi.mock("./VaultPicker", async () =>
  (await import("./composerTestHarness")).vaultPickerStubModule);

import { HARNESS_FAN, relayGet, renderComposer, resetComposerHarness, routeRelay } from "./composerTestHarness";
import { Composer } from "./Composer";
import { IfConfirmHost } from "@/components/ui/ifConfirm";
import type { SavedReply } from "@/lib/relay";
import { perfLogSubscribe, type PerfEvent } from "@/lib/perfLog";

const ownerCache = () => {
  const c = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } });
  c.setQueryData(["accounts", "owner-A"], { accounts: [{ id: "acct-1", platform: "onlyfans" }], active_account_id: null });
  return c;
};

function row(id: number, text: string, over: Partial<SavedReply> = {}): SavedReply {
  return {
    id, account_id: "acct-1", title: `Title ${id}`, text, price: 0, locked_text: false, media: [],
    script_id: null, script_step: null, ...over,
  };
}
const LIST: SavedReply[] = [
  row(1, "Synthetic hello"),
  row(2, "Synthetic gallery", { price: 15, media: [{ id: 900, type: "photo" }] }),
  row(3, "Synthetic step two", { title: "Seq two", script_id: "synthetic-script", script_step: 2 }),
  row(4, "Synthetic step one", { title: "Seq one", script_id: "synthetic-script", script_step: 1 }),
];
const CURSOR_KEY = `chatterly:scriptCursor:acct-1:${HARNESS_FAN}`;

beforeEach(() => {
  resetComposerHarness();
  routeRelay("/admin/saved-replies/sequences", () => ({ list: [] }));
  routeRelay("/admin/saved-replies/stats", () => ({ stats: [] }));
  routeRelay("/admin/saved-replies", () => ({ list: LIST }));
  routeRelay("/messages/templates", () => []);
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

const textbox = () => screen.getByPlaceholderText('Press "/" + keyword to quickly search scripts') as HTMLTextAreaElement;
const panel = () => screen.getByRole("dialog", { name: "Scripts" });
const cardList = () => within(panel()).queryByRole("list", { name: "Script cards" });
const card = (text: string) => within(cardList()!).getByText(text).closest("button")!;

async function openPill() {
  const utils = await renderComposer({}, ownerCache());
  fireEvent.click(screen.getByRole("button", { name: "Scripts" }));
  const dlg = await screen.findByRole("dialog", { name: "Scripts" });
  await waitFor(() => expect(within(within(dlg).getByRole("list", { name: "Script cards" })).getByText("Synthetic hello")).toBeInTheDocument());
  return utils;
}

describe("Scripts popover: scripts.step", () => {
  let steps: PerfEvent[] = [];
  let stop = () => {};
  beforeEach(() => {
    steps = [];
    stop = perfLogSubscribe((e) => { if (e.kind === "scripts.step") steps.push(e); });
  });
  afterEach(() => { stop(); vi.restoreAllMocks(); });
  const phases = () => steps.map((e) => e.phase);

  it("a card click paints once the composer holds the script, timed from the click", async () => {
    await openPill();
    const before = performance.timeOrigin + performance.now();
    fireEvent.click(card("Synthetic hello"));
    await waitFor(() => expect(textbox().value).toBe("Synthetic hello"));
    await waitFor(() => expect(phases()).toEqual(["requested", "painted"]));
    expect(steps[0].ts).toBeGreaterThanOrEqual(before);
    expect(new Set(steps.map((e) => e.opId)).size).toBe(1);
  });

  it("the inline Next step paints when it fills the composer", async () => {
    localStorage.setItem(CURSOR_KEY, JSON.stringify({ scriptId: "synthetic-script", step: 1 }));
    await renderComposer({}, ownerCache());
    const next = await screen.findByTitle("Tap to load this step into the composer");
    await waitFor(() => expect(next.textContent).toContain("step 2"));
    fireEvent.click(next);
    await waitFor(() => expect(textbox().value).toBe("Synthetic step two"));
    await waitFor(() => expect(phases()).toEqual(["requested", "painted"]));
  });

  it("a cancelled bought-media warning paints nothing", async () => {
    routeRelay("/admin/vault/fan-history?", () => ({ by_media: { 900: { was_purchased: true } } }));
    const ask = vi.spyOn(window, "confirm").mockReturnValue(false);
    await openPill();
    await waitFor(() => expect(relayGet.mock.calls.some(([p]) => String(p).startsWith("/admin/vault/fan-history"))).toBe(true));
    await act(async () => { await new Promise((r) => setTimeout(r, 0)); });
    fireEvent.click(card("Synthetic gallery"));
    await waitFor(() => expect(ask).toHaveBeenCalled());
    await act(async () => { await new Promise((r) => setTimeout(r, 60)); });
    expect(textbox().value).toBe("");
    expect(steps).toEqual([]);
  });

  it("a recipient switch while the bought-media warning is open paints nothing", async () => {
    routeRelay("/admin/vault/fan-history?", () => ({ by_media: { 900: { was_purchased: true } } }));
    const onSend = vi.fn();
    const withConfirm = (fanId: number) => (
      <>
        <Composer accountId="acct-1" fanId={fanId} onSend={onSend} />
        <IfConfirmHost />
      </>
    );
    const { rerender } = await renderComposer({}, ownerCache());
    rerender(withConfirm(HARNESS_FAN));
    await waitFor(() => expect(relayGet.mock.calls.some(([p]) => String(p).startsWith("/admin/vault/fan-history"))).toBe(true));
    await act(async () => { await new Promise((r) => setTimeout(r, 0)); });
    fireEvent.click(screen.getByRole("button", { name: "Scripts" }));
    fireEvent.click(await within(await screen.findByRole("dialog", { name: "Scripts" })).findByText("Synthetic gallery"));
    const dialog = await screen.findByRole("dialog", { name: "Confirm" });
    rerender(withConfirm(HARNESS_FAN + 1));
    fireEvent.click(within(dialog).getByRole("button", { name: "OK" }));
    await act(async () => { await new Promise((r) => setTimeout(r, 60)); });
    expect(textbox().value).toBe("");
    expect(steps).toEqual([]);
    expect(onSend).not.toHaveBeenCalled();
  });
});
