import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createElement, useState } from "react";
import { afterEach, describe, expect, it, vi, type Mock } from "vitest";

vi.mock("@/lib/relay", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/lib/relay")>();
  return { ...mod, relay: { ...mod.relay, get: vi.fn(), put: vi.fn() } };
});
vi.mock("@/hooks/useCan", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/hooks/useCan")>(),
  useAccountPlatform: () => "onlyfans",
}));

import type { LifecycleMessageConfig } from "@/hooks/useLifecycleMessageConfig";
import { relay, type VaultMedia } from "@/lib/relay";
import { readPrice } from "@/lib/sendGuards";
import { ppvLabel } from "@/components/compose/MessageCard";
import { WithEditorSave } from "@/test-utils";

import LifecycleMessageEditor from "./LifecycleMessageEditor";
import { FirstMessageField, MessageCollections } from "./MessageCollectionsCard";
import { buildPayload, initLifecycle, lifecycleIssues, lifecycleReducer, type LifecycleAction } from "./lifecycleForm";
import {
  MAX_COLLECTIONS, collectionName, collectionsReducer, type CollectionAction, type Collections,
} from "./messageCollections";

const of = (n: number, selected = 0): Collections<string> => ({
  items: Array.from({ length: n }, (_, i) => `m${i}`), ids: Array.from({ length: n }, (_, i) => i), nextId: n, selected,
});
const abc = (selected: number): Collections<string> => ({ items: ["a", "b", "c"], ids: [0, 1, 2], nextId: 3, selected });

describe("collectionsReducer", () => {
  it.each<[string, Collections<string>, CollectionAction, Collections<string>]>([
    ["add appends a blank with a fresh id and selects it", of(2), { type: "add" },
      { items: ["m0", "m1", ""], ids: [0, 1, 2], nextId: 3, selected: 2 }],
    ["add never reuses a deleted id", { items: ["a"], ids: [0], nextId: 2, selected: 0 }, { type: "add" },
      { items: ["a", ""], ids: [0, 2], nextId: 3, selected: 1 }],
    ["add stops at the max", of(MAX_COLLECTIONS, 3), { type: "add" }, of(MAX_COLLECTIONS, 3)],
    ["select picks one", of(3), { type: "select", i: 2 }, of(3, 2)],
    ["select out of range is ignored", of(3, 1), { type: "select", i: 3 }, of(3, 1)],
    ["the last one can't be deleted", of(1), { type: "remove", i: 0 }, of(1)],
    ["deleting the selected one selects the next", abc(1), { type: "remove", i: 1 },
      { items: ["a", "c"], ids: [0, 2], nextId: 3, selected: 1 }],
    ["deleting the selected last one selects the one before", abc(2), { type: "remove", i: 2 },
      { items: ["a", "b"], ids: [0, 1], nextId: 3, selected: 1 }],
    ["deleting one before the selected keeps the selection on it", abc(2), { type: "remove", i: 0 },
      { items: ["b", "c"], ids: [1, 2], nextId: 3, selected: 1 }],
    ["deleting out of range is ignored", of(2), { type: "remove", i: 5 }, of(2)],
  ])("%s", (_, s, a, want) => {
    expect(collectionsReducer(s, a, "")).toEqual(want);
  });
  it("names are Collection1..N", () => {
    expect([0, 1, 9].map(collectionName)).toEqual(["Collection1", "Collection2", "Collection10"]);
  });
});

const media = (n: number) => Array.from({ length: n }, (_, i) => ({ id: i + 1, type: "photo" }) as VaultMedia);

describe("the trigger PPV label (ppvLabel, no previews): every media is PPV once there is a price", () => {
  it.each<[number, string, string]>([
    [0, "", "0 of 0 selected as PPV"],
    [3, "", "0 of 3 selected as PPV"],
    [3, "0", "0 of 3 selected as PPV"],
    [3, "5", "3 of 3 selected as PPV"],
    [2, "12.50", "2 of 2 selected as PPV"],
    [2, "abc", "0 of 2 selected as PPV"],
  ])("%i media at %j -> %s", (n, price, want) => {
    expect(ppvLabel(media(n), readPrice(price) ?? 0, 0)).toBe(want);
  });
});

const CONFIG: LifecycleMessageConfig = {
  enabled: false, text: "", hours: 24, frequency: "once",
  messages: [
    { variants: ["a"], follow_ups: [{ text: "later", delay_minutes: 30 }], discount: null },
    { variants: ["b"], follow_ups: [], discount: { percent: 20, months: 2 } },
  ],
  media_ids: [7, 8], price_cents: 500, starts_at: null, ends_at: null, unsend_minutes: 0,
};
const RULES = { hours: { min: 1, max: 120 }, refusal: null };

describe("lifecycle collections ride the lifecycle reducer", () => {
  const run = (actions: LifecycleAction[]) => actions.reduce(lifecycleReducer, initLifecycle(CONFIG, "x"));
  it("add / select / remove move the selection; the last message stays", () => {
    expect(run([{ type: "addMessage" }]).selected).toBe(2);
    expect(run([{ type: "selectMessage", i: 1 }]).selected).toBe(1);
    expect(run([{ type: "selectMessage", i: 1 }, { type: "removeMessage", i: 0 }])).toMatchObject({ selected: 0 });
    expect(run([{ type: "removeMessage", i: 0 }, { type: "removeMessage", i: 0 }]).messages).toHaveLength(1);
    expect(run(Array.from({ length: 12 }, () => ({ type: "addMessage" }) as const)).messages).toHaveLength(MAX_COLLECTIONS);
  });
  it.each<[string, LifecycleAction[]]>([
    ["a follow-up", [{ type: "patchMessage", id: 0, patch: { variants: [" "] } }]],
    ["a discount", [{ type: "patchMessage", id: 1, patch: { variants: [""] } }]],
  ])("a collection with %s but no first message blocks the save instead of being dropped", (_, actions) => {
    const s = run(actions);
    expect(lifecycleIssues(s, RULES).invalid).toBe(true);
    expect(buildPayload(s, RULES)).toBeNull();
  });
  it("a late patch for a deleted collection is dropped, not written into the one that took its place", () => {
    const removed = run([{ type: "removeMessage", i: 0 }]);
    expect(lifecycleReducer(removed, { type: "patchMessage", id: 0, patch: { variants: ["late"] } })).toBe(removed);
    expect(run([{ type: "addMessage" }, { type: "patchMessage", id: 2, patch: { variants: ["new"] } }]).messages[2].variants)
      .toEqual(["new"]);
  });
  it("selecting a collection does not change the payload", () => {
    const base = buildPayload(run([]), RULES);
    expect(base).not.toBeNull();
    expect(buildPayload(run([{ type: "selectMessage", i: 1 }]), RULES)).toEqual(base);
  });
});

function Harness({ initial }: { initial: string[] }) {
  const [variants, setVariants] = useState(initial);
  return createElement(FirstMessageField, { id: "fm", variants, onChange: setVariants });
}

describe("FirstMessageField inserts at the cursor", () => {
  afterEach(cleanup);
  it.each<[string, string[], number, number, string]>([
    ["{name} in the middle", ["ab"], 0, 1, "a{name}b"],
    ["{name} into the focused variant", ["one", "two"], 1, 3, "two{name}"],
  ])("%s", async (_, initial, which, at, want) => {
    render(createElement(Harness, { initial }));
    const ta = document.getElementById(`fm-${which}`) as HTMLTextAreaElement;
    fireEvent.focus(ta);
    ta.setSelectionRange(at, at);
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "{name}" })); });
    expect((document.getElementById(`fm-${which}`) as HTMLTextAreaElement).value).toBe(want);
  });
  it("an emoji goes in at the cursor", async () => {
    render(createElement(Harness, { initial: ["hey you"] }));
    const ta = screen.getByLabelText("First message") as HTMLTextAreaElement;
    fireEvent.focus(ta);
    ta.setSelectionRange(3, 3);
    const btn = screen.getAllByTitle(/^Insert /)[0];
    const em = btn.textContent ?? "";
    await act(async () => { fireEvent.click(btn); });
    expect((screen.getByLabelText("First message") as HTMLTextAreaElement).value).toBe(`hey${em} you`);
  });
});

describe("the lifecycle Message card: collections + one trigger-level Media & price block", () => {
  const get = relay.get as unknown as Mock;
  const put = relay.put as unknown as Mock;
  afterEach(() => { cleanup(); vi.clearAllMocks(); });
  const mount = async () => {
    get.mockImplementation((p: string) => {
      if (p.startsWith("/admin/lifecycle-message-config/buyers")) return Promise.resolve({ window_days: 7, buyers: [] });
      if (p.startsWith("/admin/lifecycle-message-config")) {
        return Promise.resolve({ account_id: "acc", kind: "expiry_message", config: CONFIG, defaults: CONFIG, refusal: null });
      }
      return Promise.resolve({ subscribePrice: 9.99 });
    });
    put.mockResolvedValue({});
    render(createElement(QueryClientProvider, { client: new QueryClient({ defaultOptions: { queries: { retry: false } } }) },
      createElement(WithEditorSave, null, createElement(LifecycleMessageEditor, { accountId: "acc", kind: "expiry_message", onTouched: () => {} }))));
    return screen.findByRole("region", { name: "Collection1" });
  };
  const sidebar = () => screen.getByRole("list", { name: "Collection" });
  const mediaBlock = () => screen.getByRole("region", { name: "Media & price" });

  it("sidebar lists every collection; the pane shows the selected one's first message, follow-ups and discount", async () => {
    const pane = await mount();
    expect(within(sidebar()).getAllByRole("button").map((b) => b.textContent)).toEqual(["Collection1", "Collection2"]);
    expect((within(pane).getByLabelText("First message") as HTMLTextAreaElement).value).toBe("a");
    expect((within(pane).getByLabelText("Follow-up 1") as HTMLTextAreaElement).value).toBe("later");
    expect(within(pane).getByText(/Wait/)).toBeTruthy();
    fireEvent.click(within(sidebar()).getByRole("button", { name: "Collection2" }));
    const two = screen.getByRole("region", { name: "Collection2" });
    expect((within(two).getByLabelText("First message") as HTMLTextAreaElement).value).toBe("b");
    expect(within(two).getByRole("switch", { name: "Give a renewal discount of" })).toHaveAttribute("aria-checked", "true");
    expect(screen.getByRole("button", { name: "What is a collection" })).toBeTruthy();
  });

  it("Media & price renders once, outside the pane, and survives a collection switch", async () => {
    const pane = await mount();
    expect(screen.getAllByRole("region", { name: "Media & price" })).toHaveLength(1);
    expect(pane.contains(mediaBlock())).toBe(false);
    expect(within(mediaBlock()).getByText("Sent with the first message of every collection.")).toBeTruthy();
    expect(within(mediaBlock()).getByText("2 of 2 selected as PPV")).toBeTruthy();
    const price = within(mediaBlock()).getByLabelText("Message price") as HTMLInputElement;
    fireEvent.change(price, { target: { value: "9" } });
    fireEvent.click(within(sidebar()).getByRole("button", { name: "Collection2" }));
    expect(within(mediaBlock()).getByLabelText("Message price")).toBe(price);
    expect(price.value).toBe("9");
    expect(screen.getByRole("region", { name: "Collection2" }).contains(mediaBlock())).toBe(false);
    expect(within(mediaBlock()).getByText("2 of 2 selected as PPV")).toBeTruthy();
  });

  it("+ adds and selects; Delete Collection removes; the last one can't be deleted; max 10", async () => {
    await mount();
    const add = screen.getByRole("button", { name: "Add collection" });
    fireEvent.click(add);
    expect(screen.getByRole("region", { name: "Collection3" })).toBeTruthy();
    for (let i = 3; i < MAX_COLLECTIONS; i++) fireEvent.click(add);
    expect(within(sidebar()).getAllByRole("button")).toHaveLength(MAX_COLLECTIONS);
    expect(add).toBeDisabled();
    for (let i = MAX_COLLECTIONS; i > 1; i--) fireEvent.click(screen.getByRole("button", { name: "Delete Collection" }));
    expect(within(sidebar()).getAllByRole("button")).toHaveLength(1);
    expect(screen.getByRole("button", { name: "Delete Collection" })).toBeDisabled();
  });

  it("Save writes every collection as before, whatever is selected", async () => {
    await mount();
    fireEvent.click(within(sidebar()).getByRole("button", { name: "Collection2" }));
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Save" })); });
    await waitFor(() => expect(put).toHaveBeenCalledTimes(1));
    expect(put.mock.calls[0][1].config).toEqual(buildPayload(initLifecycle(CONFIG, "x"), RULES));
  });

  it("every other bad collection is named, not only the first; the selected one says what to fix", async () => {
    await mount();
    fireEvent.click(screen.getByRole("button", { name: "Add collection" }));
    fireEvent.click(within(sidebar()).getByRole("button", { name: "Collection1" }));
    fireEvent.change(screen.getByLabelText("First message"), { target: { value: "" } });
    fireEvent.click(within(sidebar()).getByRole("button", { name: "Collection2" }));
    fireEvent.change(screen.getByLabelText("First message"), { target: { value: "" } });
    fireEvent.click(within(sidebar()).getByRole("button", { name: "Collection1" }));
    expect(screen.getByText("Collection2 needs a fix before you can save.")).toBeTruthy();
    expect(screen.getByRole("region", { name: "Collection1" }).textContent)
      .toContain("Write a first message: its follow-ups and discount go out with it.");
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
  });

  it("a caption import still loading when its collection is deleted is dropped", async () => {
    await mount();
    let finish: (t: string) => void = () => {};
    const file = { name: "c.txt", text: () => new Promise<string>((r) => { finish = r; }) };
    fireEvent.change(screen.getByTestId("import-captions-file"), { target: { files: [file] } });
    fireEvent.click(screen.getByRole("button", { name: "Delete Collection" }));
    await act(async () => { finish("late one\nlate two"); });
    const pane = screen.getByRole("region", { name: "Collection1" });
    expect((within(pane).getByLabelText("First message") as HTMLTextAreaElement).value).toBe("b");
    expect(within(pane).queryByDisplayValue("late one")).toBeNull();
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Save" })); });
    await waitFor(() => expect(put).toHaveBeenCalledTimes(1));
    expect(put.mock.calls[0][1].config.messages).toEqual([{ variants: ["b"], follow_ups: [], discount: { percent: 20, months: 2 } }]);
  });

  it("a caption import lands in its own collection even after switching away", async () => {
    await mount();
    let finish: (t: string) => void = () => {};
    const file = { name: "c.txt", text: () => new Promise<string>((r) => { finish = r; }) };
    fireEvent.change(screen.getByTestId("import-captions-file"), { target: { files: [file] } });
    fireEvent.click(within(sidebar()).getByRole("button", { name: "Collection2" }));
    await act(async () => { finish("late one"); });
    expect(screen.getAllByLabelText(/^First message/).map((t) => (t as HTMLTextAreaElement).value)).toEqual(["b"]);
    fireEvent.click(within(sidebar()).getByRole("button", { name: "Collection1" }));
    expect(screen.getAllByLabelText(/^First message/).map((t) => (t as HTMLTextAreaElement).value)).toEqual(["a", "late one"]);
  });

  it("phone: the sidebar becomes a row above the pane", async () => {
    await mount();
    expect(sidebar().className).toContain("max-md:flex-row");
    expect(sidebar().closest("[data-collections]")?.className).toContain("max-md:flex-col");
  });
});

describe("MessageCollections single fixed collection", () => {
  afterEach(cleanup);
  it("shows a lone collection with no add handler as a label, not a dead button", () => {
    render(createElement(MessageCollections, { count: 1, selected: 0, onSelect: () => {}, children: null }));
    expect(screen.queryByRole("button", { name: "Collection1" })).toBeNull();
    expect(within(screen.getByRole("list", { name: "Collection" })).getByText("Collection1")).toHaveAttribute("aria-current", "true");
  });
  it("keeps collections clickable when more can be added", () => {
    const onSelect = vi.fn();
    render(createElement(MessageCollections, { count: 2, selected: 0, onSelect, onAdd: () => {}, children: null }));
    fireEvent.click(screen.getByRole("button", { name: "Collection2" }));
    expect(onSelect).toHaveBeenCalledWith(1);
  });
});
