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

import { HARNESS_FAN, HARNESS_FAN_SENT, relayGet, renderComposer, resetComposerHarness, routeRelay, routeRelayExact } from "./composerTestHarness";
import { fanSentKey } from "@/hooks/useSavedReplies";
import type { SavedReply } from "@/lib/relay";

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
const LIST = [
  row(1, "Synthetic hello"),
  row(3, "Synthetic step two", { title: "Seq two", script_id: "synthetic-script", script_step: 2 }),
  row(4, "Synthetic step one", { title: "Seq one", script_id: "synthetic-script", script_step: 1 }),
  row(5, "Other run", { script_id: "other-script", script_step: 1 }),
];
const CURSOR_KEY = `chatterly:scriptCursor:acct-1:${HARNESS_FAN}`;

beforeEach(() => {
  resetComposerHarness();
  routeRelay("/admin/saved-replies/sequences", () => ({ list: [] }));
  routeRelay("/admin/saved-replies/stats", () => ({ stats: [] }));
  routeRelay("/admin/saved-replies", () => ({ list: LIST }));
});
afterEach(cleanup);

const panel = () => screen.getByRole("dialog", { name: "Scripts" });
const cardList = () => within(panel()).queryByRole("list", { name: "Script cards" });
const cardTexts = () => {
  const list = cardList();
  return list ? within(list).getAllByRole("paragraph").map((p) => p.textContent) : [];
};
const card = (text: string) => within(cardList()!).getByText(text).closest("button")!;
const tab = (name: string) => within(panel()).getByRole("tab", { name });
const entry = (name: RegExp) => within(panel()).getByRole("button", { name });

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
    routeRelayExact(HARNESS_FAN_SENT, () => SENT);
    const client = ownerCache();
    await renderComposer({}, client);
    const pill = screen.getByRole("button", { name: "Scripts" });
    fireEvent.click(pill);
    await waitFor(() => expect(tab("Sequence")).toHaveAttribute("aria-selected", "true"));
    expect(relayGet.mock.calls.map(([p]) => String(p))).toContain(
      `/admin/saved-replies/fan-sent?account_id=acct-1&fan_id=${HARNESS_FAN}`);
    expect(entry(/^✓ synthetic-script/)).toHaveAttribute("aria-current", "true");
    expect(entry(/^other-script/)).toBeInTheDocument();
    await waitFor(() => expect(within(card("Synthetic step two")).getByText("Bought $15")).toHaveAttribute("data-fan-sent", "ok"));
    const sent = within(card("Synthetic step one")).getByText("Sent 3 d ago");
    expect(sent).toHaveAttribute("data-fan-sent", "dim");
    expect(sent.getAttribute("title")).toMatch(/^Sent to this fan once, last /);
  });

  it("uses cached history at open and preserves the selection when fresh history arrives", async () => {
    let resolve!: (v: typeof SENT) => void;
    routeRelayExact(HARNESS_FAN_SENT, () => new Promise((r) => { resolve = r; }));
    const client = ownerCache();
    client.setQueryData(fanSentKey("acct-1", HARNESS_FAN), [{ ...SENT.list[0], id: 5, script_id: "other-script" }],
      { updatedAt: Date.now() - 60_000 });
    await renderComposer({}, client);
    fireEvent.click(screen.getByRole("button", { name: "Scripts" }));
    await waitFor(() => expect(entry(/^✓ other-script/)).toHaveAttribute("aria-current", "true"));
    await act(async () => resolve(SENT));
    await waitFor(() => expect(entry(/^✓ synthetic-script/)).toBeInTheDocument());
    expect(entry(/^other-script/)).toHaveAttribute("aria-current", "true");
    fireEvent.click(screen.getByRole("button", { name: "Scripts" }));
    fireEvent.click(screen.getByRole("button", { name: "Scripts" }));
    expect(entry(/^✓ synthetic-script/)).toHaveAttribute("aria-current", "true");
  });

  it("a local cursor still wins over the fan's last sent Sequence", async () => {
    routeRelayExact(HARNESS_FAN_SENT, () => SENT);
    localStorage.setItem(CURSOR_KEY, JSON.stringify({ scriptId: "other-script", step: 1 }));
    const client = ownerCache();
    client.setQueryData(fanSentKey("acct-1", HARNESS_FAN), SENT.list);
    await renderComposer({}, client);
    fireEvent.click(screen.getByRole("button", { name: "Scripts" }));
    await waitFor(() => expect(entry(/^other-script/)).toHaveAttribute("aria-current", "true"));
    expect(cardTexts()).toEqual(["Other run"]);
    expect(within(panel()).queryByText(/^Sent |^Bought /)).toBeNull();
  });

  it.each(["pick", "search"])("keeps a manual %s when history arrives", async (action) => {
    let resolve!: (v: typeof SENT) => void;
    routeRelayExact(HARNESS_FAN_SENT, () => new Promise((r) => { resolve = r; }));
    await renderComposer({}, ownerCache());
    fireEvent.click(screen.getByRole("button", { name: "Scripts" }));
    await waitFor(() => expect(card("Synthetic step two")).toBeInTheDocument());
    if (action === "pick") {
      fireEvent.click(tab("Sequence"));
      fireEvent.click(entry(/^other-script/));
    } else {
      fireEvent.change(within(panel()).getByRole("textbox"), { target: { value: "Synthetic" } });
    }
    await act(async () => resolve(SENT));
    if (action === "pick") {
      await waitFor(() => expect(entry(/^✓ synthetic-script/)).toBeInTheDocument());
      expect(entry(/^other-script/)).toHaveAttribute("aria-current", "true");
    } else {
      await waitFor(() => expect(within(card("Synthetic step two")).getByText("Bought $15")).toBeInTheDocument());
      expect(tab("Tag")).toHaveAttribute("aria-selected", "true");
      expect(within(panel()).getByRole("textbox")).toHaveValue("Synthetic");
    }
  });
});
