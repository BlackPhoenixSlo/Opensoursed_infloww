import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createElement } from "react";
import { afterEach, describe, expect, it, vi, type Mock } from "vitest";

vi.mock("@/lib/relay", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/lib/relay")>();
  return { ...mod, relay: { ...mod.relay, get: vi.fn(), put: vi.fn(), patch: vi.fn(), post: vi.fn() } };
});
vi.mock("@/hooks/useCan", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/hooks/useCan")>(),
  useAccountPlatform: () => "onlyfans",
}));

import { unsaved } from "@/components/automations/sentDraft";
import type { AutomationRule } from "@/hooks/useAutomations";
import { relay } from "@/lib/relay";
import { WithEditorSave } from "@/test-utils";

import { DelayedWelcomeEditor } from "./DelayedWelcomeEditor";
import { buildSave, initWelcomeState, welcomeReducer, type WelcomeAction } from "./delayedWelcomeForm";
import { MAX_VARIANTS } from "./lifecycleForm";
import PurchaseFollowupEditor from "./PurchaseFollowupEditor";

const RULE = (payload: Record<string, unknown>): AutomationRule => ({
  id: 7, account_id: "acc", name: "Welcome", kind: "send_welcome", is_enabled: true, every_seconds: 600,
  trigger: null as unknown as AutomationRule["trigger"], payload, quiet_hours: null, created_at: null, last_run: null,
  next_due_at: null, has_pending_job: false,
});
const ABC = RULE({ message: ["a", "b", "c"], follow_ups: [{ text: "later", delay_minutes: 30 }], media_ids: [4], price_cents: 500 });
const run = (actions: WelcomeAction[], rule: AutomationRule | null = ABC) => actions.reduce(welcomeReducer, initWelcomeState(rule));
const NO_RULES = { refusal: null };

describe("welcome collections are its random-pick variants", () => {
  it("one collection per stored variant, the first selected", () => {
    expect(run([]).draft).toMatchObject({ variants: ["a", "b", "c"], ids: [0, 1, 2], selected: 0 });
    expect(run([], null).draft).toMatchObject({ variants: [""], ids: [0], selected: 0 });
  });
  it("add appends a blank and selects it, up to MAX_VARIANTS", () => {
    expect(run([{ type: "addVariant" }]).draft).toMatchObject({ variants: ["a", "b", "c", ""], selected: 3 });
    const full = run(Array.from({ length: MAX_VARIANTS + 2 }, () => ({ type: "addVariant" }) as const));
    expect(full.draft.variants).toHaveLength(MAX_VARIANTS);
  });
  it("remove keeps the last one; an edit for a deleted collection is dropped, not written into its successor", () => {
    const removed = run([{ type: "removeVariant", i: 0 }]);
    expect(removed.draft.variants).toEqual(["b", "c"]);
    expect(welcomeReducer(removed, { type: "setVariant", id: 0, text: "late" }).draft).toBe(removed.draft);
    expect(run([{ type: "removeVariant", i: 0 }, { type: "setVariant", id: 2, text: "C" }]).draft.variants).toEqual(["b", "C"]);
    const one = run([{ type: "removeVariant", i: 0 }, { type: "removeVariant", i: 0 }, { type: "removeVariant", i: 0 }]);
    expect(one.draft.variants).toEqual(["c"]);
  });
  it("selecting a collection is not an edit and does not change the request", () => {
    const s = run([{ type: "selectVariant", i: 2 }]);
    expect(s.draft.selected).toBe(2);
    expect(unsaved(s)).toBe(false);
    expect(buildSave(s.draft, ABC, "acc", NO_RULES)).toEqual(buildSave(run([]).draft, ABC, "acc", NO_RULES));
  });
  it("adding or editing a collection is an edit", () => {
    expect(unsaved(run([{ type: "addVariant" }]))).toBe(true);
    expect(unsaved(run([{ type: "setVariant", id: 1, text: "B" }]))).toBe(true);
  });
  it("the request: every collection as a variant, follow-ups once for all, blanks left out as before", () => {
    const s = run([{ type: "addVariant" }, { type: "setVariant", id: 1, text: " B " }]);
    expect(buildSave(s.draft, ABC, "acc", NO_RULES)).toMatchObject({
      id: 7, patch: { payload: { message: ["a", "B", "c"], follow_ups: [{ text: "later", delay_minutes: 30 }], media_ids: [4], price_cents: 500 } },
    });
  });
  it("Import captions adds collections up to MAX_VARIANTS, skips dupes and keeps the existing ids", () => {
    const s = run([{ type: "removeVariant", i: 0 }, { type: "importVariants", items: ["b", "x", "y"] }]);
    expect(s.draft).toMatchObject({ variants: ["b", "c", "x", "y"], ids: [1, 2, 3, 4], nextId: 5 });
    expect(unsaved(s)).toBe(true);
    const many = Array.from({ length: MAX_VARIANTS + 5 }, (_, i) => `v${i}`);
    expect(run([{ type: "importVariants", items: many }]).draft.variants).toHaveLength(MAX_VARIANTS);
    const blank = run([{ type: "importVariants", items: ["p", "q"] }], null).draft;
    expect(blank).toMatchObject({ variants: ["p", "q"], ids: [0, 1], nextId: 2 });
    const base = run([]);
    expect(welcomeReducer(base, { type: "importVariants", items: ["a"] }).draft).toBe(base.draft);
  });
  it("a reload after a save keeps the selected collection", () => {
    const s = run([{ type: "selectVariant", i: 2 }, { type: "saved" }, { type: "landed", rule: ABC }]);
    expect(s.draft.selected).toBe(2);
  });
});

const client = () => new QueryClient({ defaultOptions: { queries: { retry: false } } });
const mountIn = (el: ReturnType<typeof createElement>) =>
  render(createElement(QueryClientProvider, { client: client() }, createElement(WithEditorSave, null, el)));
const sidebar = () => screen.getByRole("list", { name: "Collection" });
const media = () => screen.getByRole("region", { name: "Media & price" });

describe("the welcome Message card", () => {
  const get = relay.get as unknown as Mock;
  const patch = relay.patch as unknown as Mock;
  afterEach(() => { cleanup(); vi.clearAllMocks(); });
  const mount = async () => {
    get.mockImplementation((p: string) => Promise.resolve(p.startsWith("/admin/automation-rules") ? { rules: [ABC] } : {}));
    patch.mockImplementation((_p: string, body: { payload: Record<string, unknown> }) => Promise.resolve({ ...ABC, payload: body.payload }));
    mountIn(createElement(DelayedWelcomeEditor, { accountId: "acc", onTouched: () => {} }));
    return screen.findByRole("region", { name: "Collection1" });
  };

  it("each collection holds one variant; the pane shows the selected one", async () => {
    const pane = await mount();
    expect(within(sidebar()).getAllByRole("button").map((b) => b.textContent)).toEqual(["Collection1", "Collection2", "Collection3"]);
    expect((within(pane).getByRole("textbox", { name: "Message" }) as HTMLTextAreaElement).value).toBe("a");
    fireEvent.click(within(sidebar()).getByRole("button", { name: "Collection3" }));
    const three = screen.getByRole("region", { name: "Collection3" });
    expect((within(three).getByRole("textbox", { name: "Message" }) as HTMLTextAreaElement).value).toBe("c");
  });

  it("follow-ups and Media & price render once, outside the pane, labelled for every collection", async () => {
    const pane = await mount();
    const fu = screen.getByRole("region", { name: "Follow-up messages" });
    expect(pane.contains(fu)).toBe(false);
    expect(pane.contains(media())).toBe(false);
    expect(screen.getAllByRole("region", { name: "Media & price" })).toHaveLength(1);
    expect(within(fu).getByText("Sent after every collection.")).toBeTruthy();
    expect((within(fu).getByLabelText("Follow-up 1") as HTMLTextAreaElement).value).toBe("later");
    expect(within(fu).getByRole("button", { name: "Add message" })).toBeTruthy();
    expect(within(pane).queryByRole("button", { name: "Add message" })).toBeNull();
  });

  it("check-every, the after-OF-welcome switch and the Brain note stay reachable", async () => {
    await mount();
    expect(screen.getByRole("spinbutton", { name: "Check every (minutes)" })).toHaveValue(10);
    expect(screen.getByRole("switch", { name: /welcome message is message 1/ })).toBeTruthy();
  });

  it("Import captions in the pane adds collections from a pasted list", async () => {
    await mount();
    fireEvent.click(screen.getByRole("button", { name: "Import captions" }));
    fireEvent.change(screen.getByRole("textbox", { name: "Paste captions" }), { target: { value: "x\ny" } });
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Add pasted" })); });
    expect(within(sidebar()).getAllByRole("button").map((b) => b.textContent))
      .toEqual(["Collection1", "Collection2", "Collection3", "Collection4", "Collection5"]);
    fireEvent.click(within(sidebar()).getByRole("button", { name: "Collection5" }));
    expect((screen.getByRole("textbox", { name: "Message" }) as HTMLTextAreaElement).value).toBe("y");
  });

  it("Save writes every collection as a variant, whatever is selected", async () => {
    await mount();
    fireEvent.click(screen.getByRole("button", { name: "Add collection" }));
    fireEvent.change(screen.getByRole("textbox", { name: "Message" }), { target: { value: "d" } });
    fireEvent.click(within(sidebar()).getByRole("button", { name: "Collection2" }));
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Save" })); });
    await waitFor(() => expect(patch).toHaveBeenCalledTimes(1));
    expect(patch.mock.calls[0][1].payload).toMatchObject({ message: ["a", "b", "c", "d"], follow_ups: [{ text: "later", delay_minutes: 30 }] });
  });
});

describe("the purchase Message card: one fixed collection", () => {
  const get = relay.get as unknown as Mock;
  afterEach(() => { cleanup(); vi.clearAllMocks(); });
  const mount = async () => {
    const config = { enabled: false, text: "Thanks", media_ids: [], price_cents: 0, starts_at: null, ends_at: null, unsend_minutes: 0, frequency: "every", delay_range: [1, 3] };
    get.mockImplementation((p: string) => Promise.resolve(p.startsWith("/admin/purchase-followup-config")
      ? { account_id: "acc", defaults: config, config } : {}));
    mountIn(createElement(PurchaseFollowupEditor, { accountId: "acc", onTouched: () => {} }));
    return screen.findByRole("region", { name: "Collection1" });
  };

  it("one collection, no + or Delete, no Add message; Media & price outside the pane", async () => {
    const pane = await mount();
    expect(within(sidebar()).queryAllByRole("button")).toHaveLength(0);
    expect(within(sidebar()).getAllByRole("listitem").map((b) => b.textContent)).toEqual(["Collection1"]);
    expect(screen.queryByRole("button", { name: "Add collection" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Delete Collection" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Add message" })).toBeNull();
    expect((within(pane).getByRole("textbox", { name: "Message" }) as HTMLTextAreaElement).value).toBe("Thanks");
    expect(pane.contains(media())).toBe(false);
  });
});
