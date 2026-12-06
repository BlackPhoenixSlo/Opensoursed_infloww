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
import userEvent from "@testing-library/user-event";
import { QueryClient } from "@tanstack/react-query";

vi.mock("@/lib/relay", async (orig) =>
  (await import("./composerTestHarness")).mockRelayModule(await orig()));
vi.mock("./VaultPicker", async () =>
  (await import("./composerTestHarness")).vaultPickerStubModule);

import { HARNESS_FAN, relayGet, relayPost, renderComposer, resetComposerHarness, routeRelay } from "./composerTestHarness";
import { TemplatePicker } from "./TemplatePicker";
import { relay, RelayError, type SavedReply, type SavedReplySequenceMeta } from "@/lib/relay";
import { renderWithProviders } from "@/test-utils";
import { fanSentKey } from "@/hooks/useSavedReplies";
import { chatDraftKey } from "@/lib/chatDrafts";
import { IfModal } from "@/components/ui/ifModal";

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
const photo = (id: number) => ({ id, type: "photo" });
const THUMB = { id: 900, type: "photo", files: { thumb: { url: "https://cdn.example/t900.jpg" } } };
const LIST: SavedReply[] = [
  row(1, "Synthetic hello", { tags: ["VIP"], notes: "Use on new fans" }),
  row(2, "Synthetic gallery", {
    tags: ["VIP"], price: 15, media: [THUMB, ...Array.from({ length: 6 }, (_, i) => photo(901 + i)), { id: 990, type: "video" }],
    gif_id: "g1", previews: [900], tagged_users: [77],
  }),
  row(3, "Synthetic step two", { title: "Seq two", script_id: "synthetic-script", script_step: 2, tags: ["Late"] }),
  row(4, "Synthetic step one", { title: "Seq one", script_id: "synthetic-script", script_step: 1, tags: ["Late"] }),
  row(5, "Other run", { script_id: "other-script", script_step: 1, tags: ["Late"] }),
];
const WELCOME = { id: 1, template: "reply_on_subscribe", text: "Welcome in", displayText: "Welcome in", mediaCount: 0, price: 0 };
const CURSOR_KEY = `chatterly:scriptCursor:acct-1:${HARNESS_FAN}`;
const meta = (name: string, position: number | null): SavedReplySequenceMeta =>
  ({ name, position, created_by: null, description: null, created_at: null, updated_at: null });
const CUSTOM = { list: [meta("synthetic-script", 0)] };
const STATS = {
  stats: [
    { id: 2, sends: 4, paid_sends: 2, buys: 1, revenue_cents: 1500 },
    { id: 4, sends: 3, paid_sends: 1, buys: 1, revenue_cents: 999 },
  ],
};
const statsCalls = () => relayGet.mock.calls.filter(([p]) => String(p).startsWith("/admin/saved-replies/stats"));

beforeEach(() => {
  resetComposerHarness();
  routeRelay("/admin/saved-replies/sequences", () => CUSTOM);
  routeRelay("/admin/saved-replies/stats", () => STATS);
  routeRelay("/admin/saved-replies", () => ({ list: LIST }));
  routeRelay("/messages/templates", () => [WELCOME]);
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

const textbox = () => screen.getByPlaceholderText('Press "/" + keyword to quickly search scripts') as HTMLTextAreaElement;
const panel = () => screen.getByRole("dialog", { name: "Scripts" });
const cardList = () => within(panel()).queryByRole("list", { name: "Script cards" });
const cardTexts = () => {
  const list = cardList();
  return list ? within(list).getAllByRole("paragraph").map((p) => p.textContent) : [];
};
const card = (text: string) => within(cardList()!).getByText(text).closest("button")!;
const tab = (name: string) => within(panel()).getByRole("tab", { name });
const entry = (name: RegExp) => within(panel()).getByRole("button", { name });

async function openPill(client?: QueryClient) {
  const utils = await renderComposer({}, client ?? ownerCache());
  fireEvent.click(screen.getByRole("button", { name: "Scripts" }));
  await waitFor(() => expect(cardTexts()).toContain("Synthetic hello"));
  return utils;
}

describe("Scripts popover: panel", () => {
  it("the pill opens a panel with Tag / Sequence tabs, the search, Expanded view on and Manage; no local badge, no counter", async () => {
    await openPill();
    expect(within(panel()).getAllByRole("tab").map((t) => t.textContent)).toEqual(["Tag", "Sequence"]);
    expect(tab("Tag")).toHaveAttribute("aria-selected", "true");
    expect(within(panel()).getByPlaceholderText("Search script names and text")).toBeInTheDocument();
    expect(within(panel()).getByRole("switch", { name: "Expanded view" })).toHaveAttribute("aria-checked", "true");
    expect(within(panel()).getByRole("button", { name: "Manage" })).toBeEnabled();
    expect(within(panel()).queryByText("local")).toBeNull();
    expect(within(panel()).queryByText(/▶/)).toBeNull();
    expect(within(panel()).queryByText(/\d+ of \d+/)).toBeNull();
    expect(within(panel()).getByText("Click to insert · double-click to send")).toBeInTheDocument();
  });

  it("is anchored to the pill by its right edge, never wider than the viewport minus 16px", async () => {
    const size = { w: window.innerWidth, h: window.innerHeight };
    try {
      for (const [width, right] of [[1280, "100px"], [600, "8px"]] as const) {
        Object.assign(window, { innerWidth: width, innerHeight: 800 });
        await renderComposer({}, ownerCache());
        const pill = screen.getByRole("button", { name: "Scripts" });
        vi.spyOn(pill, "getBoundingClientRect").mockReturnValue({ top: 700, bottom: 730, left: 1100, right: 1180 } as DOMRect);
        fireEvent.click(pill);
        await waitFor(() => expect(panel().style.right).toBe(right));
        expect(panel().style.bottom).toBe("108px");
        expect(panel().style.left).toBe("");
        cleanup();
      }
    } finally {
      Object.assign(window, { innerWidth: size.w, innerHeight: size.h });
    }
  });

  it("the Tag tab's Entry list reads All scripts, each tag, Uncategorized; All scripts leads with the OF welcome template, cards led by title", async () => {
    await openPill();
    const tags = () => within(within(panel()).getByRole("list", { name: "Tag list" })).getAllByRole("button");
    await waitFor(() => expect(tags().map((t) => t.textContent)).toEqual([
      "All scripts5 scripts·66.67%·$24.99", "Late3 scripts·100.00%·$9.99", "VIP2 scripts·50.00%·$15.00", "Uncategorized0 scripts·—·—",
    ]));
    expect(tags()[0]).toHaveAttribute("aria-current", "true");
    expect(cardTexts()).toEqual([
      "Welcome in", "Synthetic hello", "Synthetic gallery", "Synthetic step two", "Synthetic step one", "Other run",
    ]);
    expect(within(card("Welcome in")).getByText("👋 welcome")).toBeInTheDocument();
    expect(within(card("Synthetic hello")).getByText("Title 1")).toBeInTheDocument();
  });

  it("cards keep the note, GIF, free-preview and @tagged chips", async () => {
    await openPill();
    const hello = within(card("Synthetic hello"));
    expect(hello.getByLabelText("Internal notes")).toHaveTextContent("Use on new fans");
    const gallery = within(card("Synthetic gallery"));
    expect(gallery.getByText("🎬 gif")).toBeInTheDocument();
    expect(gallery.getByText("👁 1 free")).toBeInTheDocument();
    expect(gallery.getByText("@1 tagged")).toBeInTheDocument();
  });

  it("picking a tag or Uncategorized fills the pane; an empty pane reads No data", async () => {
    await openPill();
    fireEvent.click(entry(/^VIP/));
    expect(cardTexts()).toEqual(["Synthetic hello", "Synthetic gallery"]);
    fireEvent.click(entry(/^Uncategorized/));
    expect(cardList()).toBeNull();
    expect(within(panel()).getByText("No data")).toBeInTheDocument();
  });

  it("the Sequence tab lists Sequences in Custom order (no position last) with their Scripts by step; its search is an icon", async () => {
    await openPill();
    fireEvent.click(tab("Sequence"));
    const seqs = () => within(within(panel()).getByRole("list", { name: "Sequence list" })).getAllByRole("button");
    await waitFor(() => expect(seqs().map((s) => s.textContent)).toEqual(["synthetic-script2 scripts·100.00%·$9.99", "other-script1 script·—·—"]));
    expect(cardTexts()).toEqual(["Synthetic step one", "Synthetic step two"]);
    fireEvent.click(entry(/^other-script/));
    expect(cardTexts()).toEqual(["Other run"]);
    fireEvent.click(entry(/^synthetic-script/));
    expect(within(panel()).queryByPlaceholderText("Search script names and text")).toBeNull();
    fireEvent.click(within(panel()).getByRole("button", { name: "Search script names and text" }));
    fireEvent.change(within(panel()).getByPlaceholderText("Search script names and text"), { target: { value: "two" } });
    expect(cardTexts()).toEqual(["Synthetic step two"]);
  });
});

describe("Scripts popover: Sequence tab", () => {
  const sequenceNames = () =>
    within(within(panel()).getByRole("list", { name: "Sequence list" })).getAllByRole("button").map((s) => s.textContent);

  it('cards lead with a zero-padded step label, carry the title as tooltip and name only, and a connector to the next step', async () => {
    await openPill();
    fireEvent.click(tab("Sequence"));
    const one = within(cardList()!).getByRole("button", { name: "Seq one" });
    const two = within(cardList()!).getByRole("button", { name: "Seq two" });
    expect(within(one).getByText("01")).toBeInTheDocument();
    expect(within(two).getByText("02")).toBeInTheDocument();
    expect(one).toHaveAttribute("title", "Seq one");
    expect(within(one).queryByText("Seq one")).toBeNull();
    expect(one.closest("li")!.querySelector("[data-connector]")).not.toBeNull();
    expect(two.closest("li")!.querySelector("[data-connector]")).toBeNull();
    fireEvent.click(tab("Tag"));
    expect(within(card("Synthetic step one")).getByText("Seq one")).toBeInTheDocument();
    expect(card("Synthetic step one").closest("li")!.querySelector("[data-connector]")).toBeNull();
  });

  it("an untitled step is named and titled by its text's first line", async () => {
    resetComposerHarness();
    routeRelay("/admin/saved-replies/sequences", () => CUSTOM);
    routeRelay("/admin/saved-replies", () => ({
      list: [...LIST, row(6, "Imported opener\nmore", { title: null, script_id: "synthetic-script", script_step: 3 })],
    }));
    await openPill();
    fireEvent.click(tab("Sequence"));
    const imported = within(cardList()!).getByRole("button", { name: "Imported opener" });
    expect(imported).toHaveAttribute("title", "Imported opener");
    expect(within(imported).getByText("03")).toBeInTheDocument();
  });

  it("a failed Sequence order read (403) lists Sequences in name order", async () => {
    resetComposerHarness();
    routeRelay("/admin/saved-replies/sequences", () => Promise.reject(new RelayError(403, { detail: "Your role does not allow Scripts" })));
    routeRelay("/admin/saved-replies/stats", () => STATS);
    routeRelay("/admin/saved-replies", () => ({ list: LIST }));
    await openPill();
    fireEvent.click(tab("Sequence"));
    await waitFor(() => expect(relayGet.mock.calls.some(([p]) => String(p).startsWith("/admin/saved-replies/sequences"))).toBe(true));
    await waitFor(() => expect(sequenceNames()).toEqual(["other-script1 script·—·—", "synthetic-script2 scripts·100.00%·$9.99"]));
    expect(cardTexts()).toEqual(["Other run"]);
  });

  it("an order read landing after a click that reorders the open pane cancels the pending single click", async () => {
    let resolve!: (v: typeof CUSTOM) => void;
    resetComposerHarness();
    routeRelay("/admin/saved-replies/sequences", () => new Promise((r) => { resolve = r; }));
    routeRelay("/admin/saved-replies", () => ({ list: LIST }));
    const { onSend } = await openPill();
    fireEvent.click(tab("Sequence"));
    expect(cardTexts()).toEqual(["Other run"]);
    vi.useFakeTimers();
    fireEvent.click(card("Other run"));
    await act(async () => {
      resolve(CUSTOM);
      await vi.advanceTimersByTimeAsync(10);
    });
    expect(cardTexts()).toEqual(["Synthetic step one", "Synthetic step two"]);
    await act(async () => { vi.advanceTimersByTime(1000); });
    expect(textbox().value).toBe("");
    expect(panel()).toBeInTheDocument();
    expect(onSend).not.toHaveBeenCalled();
  });

  it.each<[string, (c: HTMLElement) => Promise<void>]>([
    ["a click then Enter", async (c) => {
      vi.useFakeTimers();
      fireEvent.click(c);
      await act(async () => { vi.advanceTimersByTime(250); });
      vi.useRealTimers();
      expect(textbox().value).toBe("Synthetic step one");
      await act(async () => { fireEvent.keyDown(textbox(), { key: "Enter" }); });
    }],
    ["a double-click", async (c) => {
      fireEvent.click(c);
      fireEvent.click(c);
      fireEvent.doubleClick(c);
    }],
  ])("a step picked from the Sequence tab and sent by %s carries its Sequence and step: the next step moves on", async (_how, send) => {
    const { onSend } = await openPill();
    fireEvent.click(tab("Sequence"));
    await send(within(cardList()!).getByRole("button", { name: "Seq one" }));
    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    expect(onSend).toHaveBeenCalledWith(expect.objectContaining({ text: "Synthetic step one" }));
    await waitFor(() => expect(JSON.parse(localStorage.getItem(CURSOR_KEY) ?? "null"))
      .toMatchObject({ scriptId: "synthetic-script", step: 1 }));
    await waitFor(() => expect(screen.getByTitle("Tap to load this step into the composer").textContent)
      .toContain("Next in “synthetic-script” · step 2"));
  });
});

describe("Scripts popover: phone sheet", () => {
  const real = window.matchMedia;
  beforeEach(() => {
    window.matchMedia = vi.fn((q: string) => ({
      matches: q === "(max-width: 767.98px)", media: q, addEventListener: () => {}, removeEventListener: () => {},
    })) as unknown as typeof window.matchMedia;
  });
  afterEach(() => { window.matchMedia = real; });

  it("is a full-width bottom sheet that keeps the tabs, picks the Entry from a native select and shows the search", async () => {
    await openPill();
    expect(panel().style.left).toBe("0px");
    expect(panel().style.right).toBe("0px");
    expect(panel().style.width).toBe("");
    expect(panel().style.maxHeight).toBe("calc(var(--vvh, 100dvh) * 0.8)");
    expect(panel().style.top).toBe("calc(var(--vvt, 0px) + var(--vvh, 100dvh))");
    expect(panel().style.transform).toBe("translateY(-100%)");
    expect(within(panel()).getAllByRole("tab").map((t) => t.textContent)).toEqual(["Tag", "Sequence"]);
    expect(within(panel()).getByRole("switch", { name: "Expanded view" })).toBeInTheDocument();
    expect(within(panel()).getByRole("button", { name: "Manage" })).toBeEnabled();
    expect(within(panel()).queryByRole("list", { name: "Tag list" })).toBeNull();
    const pickTag = within(panel()).getByRole("combobox", { name: "Pick tag" });
    expect([...(pickTag as HTMLSelectElement).options].map((o) => o.textContent))
      .toEqual(["All scripts · 5", "Late · 3", "VIP · 2", "Uncategorized · 0"]);
    fireEvent.change(pickTag, { target: { value: "VIP" } });
    expect(cardTexts()).toEqual(["Synthetic hello", "Synthetic gallery"]);

    fireEvent.click(tab("Sequence"));
    expect(within(panel()).getByPlaceholderText("Search script names and text")).toBeInTheDocument();
    fireEvent.change(within(panel()).getByRole("combobox", { name: "Pick sequence" }), { target: { value: "other-script" } });
    expect(cardTexts()).toEqual(["Other run"]);
  });

  it("reads no stats: the native select shows no figures", async () => {
    await openPill();
    await waitFor(() => expect(cardTexts()).toContain("Synthetic hello"));
    await act(async () => {});
    expect(statsCalls()).toEqual([]);
  });
});

describe("Scripts popover: Expanded view", () => {
  it("on: thumbnails (6 and +N), price and Entry list counts; off: a photo / video summary, the price, no counts", async () => {
    await openPill();
    const gallery = () => within(card("Synthetic gallery"));
    const tiles = gallery().getAllByRole("presentation");
    expect(tiles).toHaveLength(6);
    expect(tiles.every((t) => t.getAttribute("src")?.startsWith("/admin/vault-ai/thumb?"))).toBe(true);
    expect(gallery().getByText("+2")).toBeInTheDocument();
    expect(gallery().getByLabelText("Price")).toHaveTextContent("$15");
    expect(within(panel()).getByText("5 scripts")).toBeInTheDocument();

    fireEvent.click(within(panel()).getByRole("switch", { name: "Expanded view" }));

    expect(gallery().queryByText("photo")).toBeNull();
    expect(gallery().getByLabelText("7 photos")).toBeInTheDocument();
    expect(gallery().getByLabelText("1 video")).toBeInTheDocument();
    expect(gallery().getByLabelText("Price")).toHaveTextContent("$15");
    expect(within(panel()).queryByText(/\d+ scripts?$/)).toBeNull();
  });

  it("on: each Entry's Stats row (count · conversion · revenue); off: none; Script cards never get a Stats box", async () => {
    await openPill();
    const tagList = () => within(panel()).getByRole("list", { name: "Tag list" });
    await waitFor(() => expect(within(tagList()).getByLabelText("Script conversion 66.67%")).toBeInTheDocument());
    expect(within(tagList()).getByLabelText("Script revenue $24.99")).toBeInTheDocument();
    expect(within(cardList()!).queryByLabelText(/^(Script sends|Buys|Script revenue|Script conversion)/)).toBeNull();

    fireEvent.click(within(panel()).getByRole("switch", { name: "Expanded view" }));

    expect(within(tagList()).queryByLabelText(/^Script (conversion|revenue)/)).toBeNull();
    expect(within(tagList()).queryByText(/\d+ scripts?$/)).toBeNull();
    expect(within(cardList()!).queryByLabelText(/^(Script sends|Buys|Script revenue|Script conversion)/)).toBeNull();
  });
});

describe("Scripts popover: stats read", () => {
  it("opening the chat reads no stats; opening the popover reads them once, and a reopen within 60 s reads none", async () => {
    await renderComposer({}, ownerCache());
    await act(async () => {});
    expect(statsCalls()).toEqual([]);
    fireEvent.click(screen.getByRole("button", { name: "Scripts" }));
    await waitFor(() => expect(statsCalls()).toHaveLength(1));
    expect(statsCalls()[0][0]).toBe("/admin/saved-replies/stats?account_id=acct-1");
    fireEvent.click(screen.getByRole("button", { name: "Scripts" }));
    fireEvent.click(screen.getByRole("button", { name: "Scripts" }));
    await waitFor(() => expect(cardTexts()).toContain("Synthetic hello"));
    expect(statsCalls()).toHaveLength(1);
  });

  it.each<[string, () => unknown]>([
    ["a 403 (role lacks the route)", () => Promise.reject(new RelayError(403, { detail: "Your role does not allow this page" }))],
    ["a 500", () => Promise.reject(new RelayError(500, { detail: "stats exploded" }))],
  ])("%s leaves the Script count only and no error text", async (_why, reply) => {
    resetComposerHarness();
    routeRelay("/admin/saved-replies/sequences", () => CUSTOM);
    routeRelay("/admin/saved-replies/stats", reply);
    routeRelay("/admin/saved-replies", () => ({ list: LIST }));
    await openPill();
    await waitFor(() => expect(statsCalls()).toHaveLength(1));
    await act(async () => {});
    const tags = within(within(panel()).getByRole("list", { name: "Tag list" })).getAllByRole("button");
    expect(tags.map((t) => t.textContent)).toEqual(["All scripts5 scripts", "Late3 scripts", "VIP2 scripts", "Uncategorized0 scripts"]);
    expect(within(panel()).queryByText(/does not allow|exploded|failed/)).toBeNull();
    expect(cardTexts()).toContain("Synthetic hello");
  });

  it("the mass and post composers' picker (no Messages Pro) reads no stats", async () => {
    renderWithProviders(<TemplatePicker accountId="acct-1" onPick={vi.fn()} hideImageTemplates />, ownerCache());
    fireEvent.click(screen.getByTitle("Insert saved template"));
    await waitFor(() => expect(screen.getByText("Synthetic hello")).toBeInTheDocument());
    await act(async () => {});
    expect(statsCalls()).toEqual([]);
  });
});

describe("Scripts popover: search", () => {
  it.each([["title", "Title 2", "Synthetic gallery"], ["text", "hello", "Synthetic hello"], ["Sequence name", "other-scr", "Other run"]])(
    "matches the %s within the open Entry; Enter inserts the first card and sends nothing",
    async (_field, q, want) => {
      const { onSend } = await openPill();
      fireEvent.change(within(panel()).getByPlaceholderText("Search script names and text"), { target: { value: q } });
      expect(cardTexts()).toEqual([want]);
      fireEvent.keyDown(within(panel()).getByPlaceholderText("Search script names and text"), { key: "Enter" });
      await waitFor(() => expect(textbox().value).toBe(want));
      expect(screen.queryByRole("dialog", { name: "Scripts" })).toBeNull();
      expect(onSend).not.toHaveBeenCalled();
    },
  );
});

describe("Scripts popover: where it opens", () => {
  it("reopening starts on Tag, All scripts with the search cleared; Expanded view survives", async () => {
    await openPill();
    fireEvent.click(tab("Sequence"));
    fireEvent.click(entry(/^synthetic-script/));
    fireEvent.click(within(panel()).getByRole("switch", { name: "Expanded view" }));
    fireEvent.click(within(panel()).getByRole("button", { name: "Search script names and text" }));
    fireEvent.change(within(panel()).getByPlaceholderText("Search script names and text"), { target: { value: "two" } });
    fireEvent.click(screen.getByRole("button", { name: "Scripts" }));
    expect(screen.queryByRole("dialog", { name: "Scripts" })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Scripts" }));
    await waitFor(() => expect(cardTexts()).toContain("Synthetic hello"));
    expect(tab("Tag")).toHaveAttribute("aria-selected", "true");
    expect(entry(/^All scripts/)).toHaveAttribute("aria-current", "true");
    expect(within(panel()).getByRole("switch", { name: "Expanded view" })).toHaveAttribute("aria-checked", "false");
    expect(within(panel()).getByPlaceholderText("Search script names and text")).toHaveValue("");
  });

  it("an active Script opens on its Sequence, also when the list resolves after the click", async () => {
    let resolve!: (v: { list: SavedReply[] }) => void;
    const late = new Promise<{ list: SavedReply[] }>((r) => { resolve = r; });
    resetComposerHarness();
    routeRelay("/admin/saved-replies", () => late);
    localStorage.setItem(CURSOR_KEY, JSON.stringify({ scriptId: "other-script", step: 1 }));
    await renderComposer({}, ownerCache());
    fireEvent.click(screen.getByRole("button", { name: "Scripts" }));
    expect(tab("Tag")).toHaveAttribute("aria-selected", "true");

    await act(async () => resolve({ list: LIST }));

    await waitFor(() => expect(tab("Sequence")).toHaveAttribute("aria-selected", "true"));
    expect(entry(/^other-script/)).toHaveAttribute("aria-current", "true");
    expect(cardTexts()).toEqual(["Other run"]);

    fireEvent.click(entry(/^synthetic-script/));
    expect(tab("Sequence")).toHaveAttribute("aria-selected", "true");

    fireEvent.click(tab("Tag"));
    fireEvent.click(screen.getByRole("button", { name: "Scripts" }));
    fireEvent.click(screen.getByRole("button", { name: "Scripts" }));
    await waitFor(() => expect(tab("Sequence")).toHaveAttribute("aria-selected", "true"));
  });
});

describe("Scripts popover: sent to this fan", () => {
  const ago = (days: number) => new Date(Date.now() - days * 86_400_000).toISOString();
  const SENT = {
    list: [
      { id: 3, script_id: "synthetic-script", script_step: 2, title: "Seq two", last_sent_at: ago(2), sends: 2,
        price_cents: 1500, bought: true, bought_cents: 1500, match: "link" },
      { id: 4, script_id: "synthetic-script", script_step: 1, title: "Seq one", last_sent_at: ago(3), sends: 1,
        price_cents: 0, bought: null, bought_cents: null, match: "text" },
    ],
  };

  it("opens on the fan's last sent Sequence with no cursor, badges its steps and marks it in the list", async () => {
    routeRelay("/admin/saved-replies/fan-sent", () => SENT);
    await renderComposer({}, ownerCache());
    fireEvent.click(screen.getByRole("button", { name: "Scripts" }));
    await waitFor(() => expect(tab("Sequence")).toHaveAttribute("aria-selected", "true"));
    expect(relayGet.mock.calls.map(([p]) => String(p))).toContain(
      `/admin/saved-replies/fan-sent?account_id=acct-1&fan_id=${HARNESS_FAN}`);
    expect(entry(/^✓ synthetic-script/)).toHaveAttribute("aria-current", "true");
    expect(entry(/^other-script/)).toBeInTheDocument();
    await waitFor(() => expect(within(card("Synthetic step two")).getByText("Bought $15")).toHaveAttribute("data-fan-sent", "ok"));
    const sent = within(card("Synthetic step one")).getByText("Sent 3d ago");
    expect(sent).toHaveAttribute("data-fan-sent", "dim");
    expect(sent.getAttribute("title")).toMatch(/^Sent to this fan once, last /);
  });

  it("stale cached history opens provisionally and the fresh read moves it to the real last Sequence", async () => {
    let resolve!: (v: typeof SENT) => void;
    routeRelay("/admin/saved-replies/fan-sent", () => new Promise((r) => { resolve = r; }));
    const client = ownerCache();
    client.setQueryData(fanSentKey("acct-1", HARNESS_FAN), [{ ...SENT.list[0], id: 5, script_id: "other-script" }],
      { updatedAt: Date.now() - 60_000 });
    await renderComposer({}, client);
    fireEvent.click(screen.getByRole("button", { name: "Scripts" }));
    await waitFor(() => expect(entry(/^✓ other-script/)).toHaveAttribute("aria-current", "true"));
    await act(async () => resolve(SENT));
    await waitFor(() => expect(entry(/^✓ synthetic-script/)).toHaveAttribute("aria-current", "true"));
  });

  it("a local cursor still wins over the fan's last sent Sequence", async () => {
    routeRelay("/admin/saved-replies/fan-sent", () => SENT);
    localStorage.setItem(CURSOR_KEY, JSON.stringify({ scriptId: "other-script", step: 1 }));
    await renderComposer({}, ownerCache());
    fireEvent.click(screen.getByRole("button", { name: "Scripts" }));
    await waitFor(() => expect(entry(/^other-script/)).toHaveAttribute("aria-current", "true"));
    expect(cardTexts()).toEqual(["Other run"]);
    expect(within(panel()).queryByText(/^Sent |^Bought /)).toBeNull();
  });

  it.each([true, false])("a script send re-reads the fan's sent list on the next open only once delivered (%s)", async (delivered) => {
    routeRelay("/admin/saved-replies/fan-sent", () => SENT);
    const fanSentCalls = () => relayGet.mock.calls.filter(([p]) => String(p).startsWith("/admin/saved-replies/fan-sent")).length;
    const { onSend } = await renderComposer({}, ownerCache());
    onSend.mockImplementationOnce(async () => ({
      tempId: -1, failure: delivered ? null : { reason: "OF said no" },
      settled: Promise.resolve(delivered ? { sent: true as const } : { sent: false as const }),
    }) as never);
    fireEvent.click(screen.getByRole("button", { name: "Scripts" }));
    await waitFor(() => expect(within(card("Synthetic step one")).getByText("Sent 3d ago")).toBeInTheDocument());
    expect(fanSentCalls()).toBe(1);
    const c = card("Synthetic step one");
    fireEvent.click(c);
    fireEvent.click(c);
    fireEvent.doubleClick(c);
    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    await act(async () => { await new Promise<void>((r) => setTimeout(r, 0)); });
    fireEvent.click(screen.getByRole("button", { name: "Scripts" }));
    await waitFor(() => expect(cardList()).not.toBeNull());
    await waitFor(() => expect(fanSentCalls()).toBe(delivered ? 2 : 1));
  });

  it("shows the badge in the Tag list too", async () => {
    routeRelay("/admin/saved-replies/fan-sent", () => SENT);
    await renderComposer({}, ownerCache());
    fireEvent.click(screen.getByRole("button", { name: "Scripts" }));
    await waitFor(() => expect(tab("Sequence")).toHaveAttribute("aria-selected", "true"));
    fireEvent.click(tab("Tag"));
    await waitFor(() => expect(within(card("Synthetic step two")).getByText("Bought $15")).toBeInTheDocument());
    expect(within(card("Synthetic hello")).queryByText(/^Sent |^Bought /)).toBeNull();
  });
});

describe("Scripts popover: click inserts, double-click sends", () => {
  it("a single click inserts after the double-click window and sends nothing", async () => {
    const { onSend } = await openPill();
    vi.useFakeTimers();
    fireEvent.click(card("Synthetic hello"));
    expect(textbox().value).toBe("");
    await act(async () => { vi.advanceTimersByTime(250); });
    expect(textbox().value).toBe("Synthetic hello");
    expect(screen.queryByRole("dialog", { name: "Scripts" })).toBeNull();
    expect(onSend).not.toHaveBeenCalled();
  });

  it.each([true, false])("a double-click sends exactly once and inserts nothing (accepted: %s)", async (delivered) => {
    const { onSend } = await openPill();
    onSend.mockImplementationOnce(async () => ({
      tempId: -1, failure: delivered ? null : { reason: "OF said no" },
      settled: Promise.resolve(delivered ? { sent: true as const } : { sent: false as const }),
    }) as never);
    vi.useFakeTimers();
    const c = card("Synthetic hello");
    fireEvent.click(c);
    fireEvent.click(c);
    fireEvent.doubleClick(c);
    await act(async () => { vi.advanceTimersByTime(1000); });
    vi.useRealTimers();
    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    expect(onSend).toHaveBeenCalledWith({ text: "Synthetic hello", savedReplyId: 1 });
    expect(textbox().value).toBe("");
    await act(async () => { await new Promise<void>((r) => queueMicrotask(r)); });
  });

  it("Escape after switching tabs, with focus on the page, closes and cancels a pending single click", async () => {
    const { onSend } = await openPill();
    vi.useFakeTimers();
    fireEvent.click(card("Synthetic hello"));
    fireEvent.mouseDown(tab("Sequence"));
    fireEvent.click(tab("Sequence"));
    expect(within(panel()).queryByPlaceholderText("Search script names and text")).toBeNull();
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(screen.queryByRole("dialog", { name: "Scripts" })).toBeNull();
    await act(async () => { vi.advanceTimersByTime(1000); });
    expect(textbox().value).toBe("");
    expect(onSend).not.toHaveBeenCalled();
  });

  it.each<[string, () => void]>([
    ["switching tabs", () => fireEvent.click(tab("Sequence"))],
    ["picking another Entry", () => fireEvent.click(entry(/^Late/))],
    ["changing the search", () =>
      fireEvent.change(within(panel()).getByPlaceholderText("Search script names and text"), { target: { value: "gallery" } })],
  ])("%s cancels a pending single click; the panel stays open", async (_how, navigate) => {
    const { onSend } = await openPill();
    vi.useFakeTimers();
    fireEvent.click(card("Synthetic hello"));
    navigate();
    await act(async () => { vi.advanceTimersByTime(1000); });
    expect(textbox().value).toBe("");
    expect(panel()).toBeInTheDocument();
    expect(onSend).not.toHaveBeenCalled();
  });

  it("with a modal open over it, Escape closes the modal and the popover stays open", async () => {
    await openPill();
    const onClose = vi.fn();
    renderWithProviders(<IfModal title="Focus help" onClose={onClose}>Shortcuts</IfModal>);
    const modal = await screen.findByRole("dialog", { name: "Focus help" });
    fireEvent.keyDown(document.activeElement ?? modal, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);
    expect(panel()).toBeInTheDocument();
  });

  it("a press on the rich editor's own text keeps Slash search open", async () => {
    const onSlashClose = vi.fn();
    renderWithProviders(
      <div data-composer-area>
        <div contentEditable="true" suppressContentEditableWarning aria-label="Rich message"><p>/synth</p></div>
        <TemplatePicker accountId="acct-1" onPick={vi.fn()} messagesPro slashQuery="synth" onSlashClose={onSlashClose} />
      </div>,
      ownerCache(),
    );
    await waitFor(() => expect(cardTexts()).toContain("Synthetic step two"));
    fireEvent.pointerDown(screen.getByText("/synth"));
    expect(onSlashClose).not.toHaveBeenCalled();
    fireEvent.pointerDown(document.body);
    expect(onSlashClose).toHaveBeenCalledTimes(1);
  });

  it("hosted inside a modal surface, Escape still closes the popover", async () => {
    renderWithProviders(
      <div role="dialog" aria-modal="true" aria-label="Chat sheet">
        <TemplatePicker accountId="acct-1" onPick={vi.fn()} messagesPro />
      </div>,
      ownerCache(),
    );
    fireEvent.click(screen.getByRole("button", { name: "Scripts" }));
    await waitFor(() => expect(cardTexts()).toContain("Synthetic hello"));
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(screen.queryByRole("dialog", { name: "Scripts" })).toBeNull();
  });

  it("an Escape that only clears the search also cancels a pending single click", async () => {
    await openPill();
    const box = () => within(panel()).getByPlaceholderText("Search script names and text") as HTMLInputElement;
    fireEvent.change(box(), { target: { value: "hello" } });
    vi.useFakeTimers();
    fireEvent.click(card("Synthetic hello"));
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(box().value).toBe("");
    await act(async () => { vi.advanceTimersByTime(1000); });
    expect(textbox().value).toBe("");
    expect(panel()).toBeInTheDocument();
  });

  it.each<[string, () => void]>([
    ["Escape", () => fireEvent.keyDown(card("Synthetic hello"), { key: "Escape" })],
    ["an outside click", () => fireEvent.pointerDown(document.body)],
    ["the pill", () => fireEvent.click(screen.getByRole("button", { name: "Scripts" }))],
  ])("closing by %s cancels a pending single click", async (_how, closeIt) => {
    const { onSend } = await openPill();
    vi.useFakeTimers();
    fireEvent.click(card("Synthetic hello"));
    closeIt();
    expect(screen.queryByRole("dialog", { name: "Scripts" })).toBeNull();
    await act(async () => { vi.advanceTimersByTime(1000); });
    expect(textbox().value).toBe("");
    expect(onSend).not.toHaveBeenCalled();
  });

  it("an Enter pick cancels a pending single click on another card", async () => {
    await openPill();
    vi.useFakeTimers();
    fireEvent.click(card("Synthetic gallery"));
    fireEvent.change(within(panel()).getByPlaceholderText("Search script names and text"), { target: { value: "hello" } });
    fireEvent.keyDown(within(panel()).getByPlaceholderText("Search script names and text"), { key: "Enter" });
    await act(async () => { vi.advanceTimersByTime(1000); });
    expect(textbox().value).toBe("Synthetic hello");
  });

  it('without a send (OF Manager) the hint reads "Click to insert" and a click inserts at once', async () => {
    const onPick = vi.fn();
    renderWithProviders(<TemplatePicker accountId="acct-1" onPick={onPick} messagesPro />, ownerCache());
    fireEvent.click(screen.getByRole("button", { name: "Scripts" }));
    await waitFor(() => expect(cardTexts()).toContain("Synthetic hello"));
    expect(within(panel()).getByText("Click to insert")).toBeInTheDocument();
    expect(within(panel()).queryByText(/double-click/)).toBeNull();
    fireEvent.click(card("Synthetic hello"));
    expect(onPick).toHaveBeenCalledWith(expect.objectContaining({ text: "Synthetic hello", replyId: 1 }));
  });
});

describe("Scripts popover: render cap", () => {
  it('draws 200 cards with "Show more" for the rest', async () => {
    resetComposerHarness();
    routeRelay("/admin/saved-replies", () => ({ list: Array.from({ length: 250 }, (_, i) => row(i + 1, `Line ${i + 1}`)) }));
    await renderComposer({}, ownerCache());
    fireEvent.click(screen.getByRole("button", { name: "Scripts" }));
    await waitFor(() => expect(cardTexts()).toHaveLength(200));
    const user = userEvent.setup();
    await user.click(within(panel()).getByRole("button", { name: "Show more (50)" }));
    expect(cardTexts()).toHaveLength(250);
  });
});

describe('Scripts popover: "/" search', () => {
  const slashTabs = () => within(panel()).getAllByRole("tab");
  const headings = () => within(cardList()!).queryAllByRole("heading").map((h) => h.textContent);
  async function slash(q: string, client?: QueryClient) {
    const user = userEvent.setup();
    const utils = await renderComposer({}, client ?? ownerCache());
    await user.type(textbox(), q);
    await waitFor(() => expect(cardList()).not.toBeNull());
    return { ...utils, user };
  }

  it('opens on the All tab with All / Script / Sequence, Expanded view and a read-only search mirroring the query; no Entry list, no Manage', async () => {
    await slash("/synth");
    expect(slashTabs().map((t) => t.textContent)).toEqual(["All", "Script", "Sequence"]);
    expect(tab("All")).toHaveAttribute("aria-selected", "true");
    expect(within(panel()).getByRole("switch", { name: "Expanded view" })).toHaveAttribute("aria-checked", "true");
    const box = within(panel()).getByRole("textbox", { name: "Search script names and text" });
    expect(box).toHaveValue("synth");
    expect(box).toHaveAttribute("readonly");
    expect(within(panel()).queryByRole("list", { name: "Tag list" })).toBeNull();
    expect(within(panel()).queryByRole("button", { name: "Manage" })).toBeNull();
    expect(headings()).toEqual(["synthetic-script"]);
    expect(cardTexts()).toEqual(["Synthetic step one", "Synthetic step two"]);
    expect(textbox()).toHaveFocus();
  });

  it('"/" alone on All lists every Sequence first, then the other Scripts led by the OF welcome template; Script lists every Script', async () => {
    const { user } = await slash("/");
    expect(headings()).toEqual(["synthetic-script", "other-script"]);
    expect(cardTexts()).toEqual([
      "Synthetic step one", "Synthetic step two", "Other run", "Welcome in", "Synthetic hello", "Synthetic gallery",
    ]);
    expect(within(card("Welcome in")).getByText("👋 welcome")).toBeInTheDocument();
    await user.click(tab("Script"));
    expect(headings()).toEqual([]);
    expect(cardTexts()).toEqual([
      "Welcome in", "Synthetic hello", "Synthetic gallery", "Synthetic step two", "Synthetic step one", "Other run",
    ]);
    expect(within(card("Welcome in")).getByText("👋 welcome")).toBeInTheDocument();
  });

  it("the Sequence tab lists Sequences whose name matches as headers with their whole run; All lists the run, its steps not repeated", async () => {
    const { user } = await slash("/synthetic");
    await user.click(tab("Sequence"));
    expect(headings()).toEqual(["synthetic-script"]);
    expect(cardTexts()).toEqual(["Synthetic step one", "Synthetic step two"]);
    expect(within(within(cardList()!).getByRole("button", { name: "Seq one" })).getByText("01")).toBeInTheDocument();
    await user.click(tab("All"));
    expect(headings()).toEqual(["synthetic-script"]);
    expect(cardTexts()).toEqual(["Synthetic step one", "Synthetic step two"]);
    await user.click(tab("Script"));
    expect(cardTexts()).toEqual(["Synthetic step two", "Synthetic step one"]);
  });

  it("a step's text alone does not list its Sequence", async () => {
    const { user } = await slash("/two");
    expect(cardTexts()).toEqual(["Synthetic step two"]);
    await user.click(tab("Sequence"));
    expect(cardList()).toBeNull();
    expect(within(panel()).getByText("No data")).toBeInTheDocument();
  });

  it("clicking the tabs or the Expanded switch keeps focus in the Composer; Enter picks the open tab's first result and sends nothing", async () => {
    const { user, onSend } = await slash("/synthetic");
    await user.click(tab("Script"));
    expect(cardTexts()[0]).toBe("Synthetic step two");
    await user.click(tab("Sequence"));
    expect(textbox()).toHaveFocus();
    await user.click(within(panel()).getByRole("switch", { name: "Expanded view" }));
    expect(textbox()).toHaveFocus();
    await user.click(within(panel()).getByRole("textbox", { name: "Search script names and text" }));
    expect(textbox()).toHaveFocus();

    await user.keyboard("{Enter}");

    expect(textbox().value).toBe("Synthetic step one");
    expect(screen.queryByRole("dialog", { name: "Scripts" })).toBeNull();
    expect(onSend).not.toHaveBeenCalled();
    expect(relayPost).not.toHaveBeenCalled();
  });

  it.each<[string, () => HTMLElement]>([
    ["a slash tab", () => tab("Sequence")],
    ["the read-only search", () => within(panel()).getByRole("textbox", { name: "Search script names and text" })],
  ])("Escape with focus on %s closes it too", async (_where, target) => {
    await slash("/step");
    target().focus();
    fireEvent.keyDown(target(), { key: "Escape" });
    expect(screen.queryByRole("dialog", { name: "Scripts" })).toBeNull();
    expect(textbox().value).toBe("/step");
  });

  it("with a modal open over it, Escape closes the modal and Slash search stays open", async () => {
    await slash("/step");
    const onClose = vi.fn();
    renderWithProviders(<IfModal title="Focus help" onClose={onClose}>Shortcuts</IfModal>);
    const modal = await screen.findByRole("dialog", { name: "Focus help" });
    fireEvent.keyDown(document.activeElement ?? modal, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);
    expect(panel()).toBeInTheDocument();
  });

  it("Escape closes; reopening is back on the All tab", async () => {
    const { user } = await slash("/step");
    await user.click(tab("Sequence"));
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog", { name: "Scripts" })).toBeNull();
    expect(textbox().value).toBe("/step");
    await user.type(textbox(), "s");
    await waitFor(() => expect(tab("All")).toHaveAttribute("aria-selected", "true"));
  });

  it.each<[string, string, string]>([
    ["Enter picks the first result", "{Enter}", "Synthetic step one"],
    ["Escape closes", "{Escape}", "/synth"],
  ])("a restored /synth draft: %s", async (_what, key, want) => {
    sessionStorage.setItem(chatDraftKey("acct-1", HARNESS_FAN), "/synth");
    const user = userEvent.setup();
    await renderComposer({}, ownerCache());
    await waitFor(() => expect(cardList()).not.toBeNull());
    expect(textbox()).toHaveFocus();
    await user.keyboard(key);
    expect(screen.queryByRole("dialog", { name: "Scripts" })).toBeNull();
    expect(textbox().value).toBe(want);
  });

  it("typing a slash query with the pill open replaces the pill; every reopen starts on the All tab", async () => {
    const user = userEvent.setup();
    await openPill();
    textbox().focus();
    await user.type(textbox(), "/synth", { skipClick: true });
    await waitFor(() => expect(within(panel()).getByRole("tablist", { name: "Search in" })).toBeInTheDocument());
    expect(tab("All")).toHaveAttribute("aria-selected", "true");
    await user.click(tab("Sequence"));
    await user.type(textbox(), " ", { skipClick: true });
    expect(screen.queryByRole("dialog", { name: "Scripts" })).toBeNull();
    await user.type(textbox(), "{Backspace}", { skipClick: true });
    await waitFor(() => expect(tab("All")).toHaveAttribute("aria-selected", "true"));
    expect(tab("Sequence")).toHaveAttribute("aria-selected", "false");
  });

  it("a Sequence order read reordering the slash results cancels a pending single click", async () => {
    let resolve!: (v: typeof CUSTOM) => void;
    resetComposerHarness();
    routeRelay("/admin/saved-replies/sequences", () => new Promise((r) => { resolve = r; }));
    routeRelay("/admin/saved-replies", () => ({ list: LIST }));
    routeRelay("/messages/templates", () => [WELCOME]);
    const { onSend } = await slash("/");
    fireEvent.click(tab("Sequence"));
    expect(headings()).toEqual(["other-script", "synthetic-script"]);
    vi.useFakeTimers();
    fireEvent.click(card("Other run"));
    await act(async () => {
      resolve(CUSTOM);
      await vi.advanceTimersByTimeAsync(10);
    });
    expect(headings()).toEqual(["synthetic-script", "other-script"]);
    await act(async () => { vi.advanceTimersByTime(1000); });
    expect(textbox().value).toBe("/");
    expect(panel()).toBeInTheDocument();
    expect(onSend).not.toHaveBeenCalled();
  });

  it("switching the slash tab cancels a pending single click", async () => {
    const { onSend } = await slash("/step");
    vi.useFakeTimers();
    fireEvent.click(card("Synthetic step two"));
    fireEvent.click(tab("Sequence"));
    await act(async () => { vi.advanceTimersByTime(1000); });
    expect(textbox().value).toBe("/step");
    expect(panel()).toBeInTheDocument();
    expect(onSend).not.toHaveBeenCalled();
  });

  it('the Send button is not intercepted: a click sends the "/keyword" draft as typed and loads no Script', async () => {
    const { user, onSend } = await slash("/step");
    await user.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    expect(onSend).toHaveBeenCalledWith({ text: "/step" });
  });

  describe("on a phone", () => {
    const real = window.matchMedia;
    beforeEach(() => {
      window.matchMedia = vi.fn((q: string) => ({
        matches: q === "(max-width: 767.98px)", media: q, addEventListener: () => {}, removeEventListener: () => {},
      })) as unknown as typeof window.matchMedia;
    });
    afterEach(() => { window.matchMedia = real; });
    const COMPOSER_TOP = 600;
    const rect = HTMLElement.prototype.getBoundingClientRect;
    beforeEach(() => {
      const spy = vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
        if (this.hasAttribute("data-composer-area")) return { top: COMPOSER_TOP, bottom: 740, left: 0, right: 390 } as DOMRect;
        if (this.tagName === "TEXTAREA") return { top: 700, bottom: 740, left: 0, right: 390 } as DOMRect;
        return rect.call(this);
      });
      return () => spy.mockRestore();
    });
    const sheetAtComposerTop = () => {
      expect(panel().style.top).toBe(`${COMPOSER_TOP}px`);
      expect(panel().style.transform).toBe("translateY(-100%)");
      expect(panel().style.maxHeight).toBe(`${Math.min(window.innerHeight * 0.8, COMPOSER_TOP)}px`);
    };

    it("opens as a full-width sheet ending at the top of the whole Composer, toolbar included, with its tabs and the Expanded switch, focus kept in the Composer", async () => {
      const user = userEvent.setup();
      await renderComposer({}, ownerCache());
      await user.type(textbox(), "/synth");
      await waitFor(() => expect(cardList()).not.toBeNull());
      expect(panel().style.left).toBe("0px");
      expect(panel().style.right).toBe("0px");
      sheetAtComposerTop();
      expect(slashTabs().map((t) => t.textContent)).toEqual(["All", "Script", "Sequence"]);
      expect(within(panel()).getByRole("switch", { name: "Expanded view" })).toBeInTheDocument();
      expect(within(panel()).queryByRole("combobox")).toBeNull();
      vi.useFakeTimers();
      await act(async () => { vi.advanceTimersByTime(60); });
      expect(textbox()).toHaveFocus();
    });

    it("a restored /synth draft opens the same sheet, and Enter picks", async () => {
      sessionStorage.setItem(chatDraftKey("acct-1", HARNESS_FAN), "/synth");
      const user = userEvent.setup();
      await renderComposer({}, ownerCache());
      await waitFor(() => expect(cardList()).not.toBeNull());
      sheetAtComposerTop();
      await user.keyboard("{Enter}");
      expect(textbox().value).toBe("Synthetic step one");
    });
  });
});

describe("Scripts popover: Manage scripts", () => {
  const manage = () => screen.getByRole("dialog", { name: "Manage scripts" });
  const manageTexts = () => {
    const list = within(manage()).queryByRole("list", { name: "Script cards" });
    return list ? within(list).getAllByRole("paragraph").map((p) => p.textContent) : [];
  };
  const writes = () => [relayPost, relay.put, relay.patch, relay.delete].flatMap((m) => vi.mocked(m).mock.calls);
  async function openManage(client?: QueryClient, props: Parameters<typeof renderComposer>[0] = {}) {
    const utils = await renderComposer(props, client ?? ownerCache());
    fireEvent.click(screen.getByRole("button", { name: "Scripts" }));
    await waitFor(() => expect(cardTexts()).toContain("Synthetic hello"));
    fireEvent.click(within(panel()).getByRole("button", { name: "Manage" }));
    return utils;
  }

  it("Manage closes the popover and opens the dialog populated: search, Tag / Sequence tabs, Entry list, cards with chips", async () => {
    await openManage();
    expect(screen.queryByRole("dialog", { name: "Scripts" })).toBeNull();
    await waitFor(() => expect(manageTexts()).toContain("Synthetic hello"));
    expect(within(manage()).getAllByRole("tab").map((t) => t.textContent)).toEqual(["Tag", "Sequence"]);
    const tags = within(within(manage()).getByRole("list", { name: "Tag list" })).getAllByRole("button");
    expect(tags.map((t) => t.textContent)).toEqual(["All scripts5 scripts", "Late3 scripts", "VIP2 scripts", "Uncategorized0 scripts"]);
    expect(within(manage()).queryByLabelText(/^(Script sends|Buys|Script revenue|Script conversion)/)).toBeNull();
    expect(manageTexts()).toEqual([
      "Welcome in", "Synthetic hello", "Synthetic gallery", "Synthetic step two", "Synthetic step one", "Other run",
    ]);
    expect(within(manage()).getByText("@1 tagged")).toBeInTheDocument();

    fireEvent.change(within(manage()).getByRole("textbox", { name: "Search script names and text" }), { target: { value: "gallery" } });
    expect(manageTexts()).toEqual(["Synthetic gallery"]);
    fireEvent.change(within(manage()).getByRole("textbox", { name: "Search script names and text" }), { target: { value: "" } });
    fireEvent.click(within(manage()).getByRole("tab", { name: "Sequence" }));
    expect(within(within(manage()).getByRole("list", { name: "Sequence list" })).getAllByRole("button").map((b) => b.textContent))
      .toEqual(["synthetic-script2 scripts", "other-script1 script"]);
    expect(manageTexts()).toEqual(["Synthetic step one", "Synthetic step two"]);
    fireEvent.click(within(manage()).getByRole("button", { name: /^other-script/ }));
    expect(manageTexts()).toEqual(["Other run"]);
  });

  it("source Scripts stay hidden unless searched with the source prefix", async () => {
    resetComposerHarness();
    routeRelay("/admin/saved-replies/sequences", () => CUSTOM);
    routeRelay("/admin/saved-replies", () => ({ list: [...LIST, row(9, "fm opener", { script_id: "FM12", script_step: 1 })] }));
    await openManage();
    await waitFor(() => expect(manageTexts()).toContain("Synthetic hello"));
    expect(manageTexts()).not.toContain("fm opener");
    fireEvent.change(within(manage()).getByRole("textbox", { name: "Search script names and text" }), { target: { value: "fm" } });
    expect(manageTexts()).toEqual(["fm opener"]);
  });

  it("a card click neither inserts nor sends, and the dialog makes no write or send request", async () => {
    const { onSend } = await openManage();
    await waitFor(() => expect(manageTexts()).toContain("Synthetic hello"));
    vi.useFakeTimers();
    const hello = within(manage()).getByText("Synthetic hello");
    fireEvent.click(hello);
    fireEvent.click(hello);
    fireEvent.doubleClick(hello);
    await act(async () => { vi.advanceTimersByTime(1000); });
    expect(manage()).toBeInTheDocument();
    expect(textbox().value).toBe("");
    expect(onSend).not.toHaveBeenCalled();
    expect(writes()).toEqual([]);
  });

  it.each<[string, () => void]>([
    ["Close", () => fireEvent.click(within(manage()).getByRole("button", { name: "Close" }))],
    ["Escape", () => fireEvent.keyDown(document.activeElement ?? manage(), { key: "Escape" })],
  ])("%s closes only the dialog and returns focus to the Scripts pill", async (_how, closeIt) => {
    await openManage();
    await waitFor(() => expect(manageTexts()).toContain("Synthetic hello"));
    const windowEscape = vi.fn();
    window.addEventListener("keydown", windowEscape);
    closeIt();
    window.removeEventListener("keydown", windowEscape);
    expect(screen.queryByRole("dialog", { name: "Manage scripts" })).toBeNull();
    expect(screen.queryByRole("dialog", { name: "Scripts" })).toBeNull();
    expect(windowEscape).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Scripts" })).toHaveFocus();
  });

  const twoCreators = () => {
    const c = ownerCache();
    c.setQueryData(["accounts", "owner-A"], {
      accounts: [{ id: "acct-A", platform: "onlyfans" }, { id: "acct-B", platform: "onlyfans" }], active_account_id: null,
    });
    return c;
  };
  const settings = (pages: string[] | null) => ({
    messaging: { ai_translation: true }, permissions: { enforced: pages != null, pages, scope: "all" },
  });

  it("with the Scripts page granted, Open Scripts page opens it on this chat's Creator in a new tab", async () => {
    routeRelay("/admin/settings/applied", () => settings(["/messages-pro", "/growth/scripts"]));
    await openManage(twoCreators(), { accountId: "acct-B" });
    const link = await within(manage()).findByRole("link", { name: "Open Scripts page" });
    expect(link).toHaveAttribute("href", "/growth/scripts?creator=acct-B");
    expect(link).toHaveAttribute("target", "_blank");
  });

  it.each<[string, () => unknown]>([
    ["the role does not grant the Scripts page", () => settings(["/messages-pro"])],
    ["applied settings are unresolved", () => new Promise(() => {})],
  ])("no Open Scripts page link when %s", async (_why, applied) => {
    routeRelay("/admin/settings/applied", applied);
    await openManage();
    await waitFor(() => expect(manageTexts()).toContain("Synthetic hello"));
    await act(async () => {});
    expect(within(manage()).queryByRole("link", { name: "Open Scripts page" })).toBeNull();
    expect(within(manage()).getByRole("button", { name: "Close" })).toBeInTheDocument();
  });
});
