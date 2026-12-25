import type { LiveCheckMethod } from "@/lib/platform";
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, screen, within } from "@testing-library/react";

const net = vi.hoisted(() => ({
  schedules: {} as Record<string, unknown>,
  del: vi.fn(async (..._a: unknown[]): Promise<unknown> => ({ success: true })),
}));
const state = vi.hoisted(() => ({ granted: null as Set<string> | null, chatter: false }));

vi.mock("@/lib/relay", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/lib/relay")>();
  return {
    ...mod,
    relay: {
      ...mod.relay,
      get: vi.fn(async (path: string, ctx?: { accountId?: string }) => {
        if (!path.startsWith("/api/of/v2/schedules?")) throw new Error(`unexpected GET ${path}`);
        const r = net.schedules[ctx?.accountId ?? ""];
        if (r instanceof Error) throw r;
        return r ?? { list: [] };
      }),
      delete: (...a: unknown[]) => net.del(...a),
    },
  };
});
vi.mock("@/contexts/UserContext", async (importOriginal) => {
  const owner = { user: { user_id: "sched-owner" } };
  const none = { user: null };
  const value = () => (state.chatter ? none : owner);
  return { ...await importOriginal<typeof import("@/contexts/UserContext")>(), useOptionalUser: value, useUser: value };
});
vi.mock("@/contexts/ChatterContext", async (importOriginal) => {
  const chatter = { chatter: { chatter_id: "ch-1" } };
  const none = { chatter: null };
  return {
    ...await importOriginal<typeof import("@/contexts/ChatterContext")>(),
    useChatter: () => (state.chatter ? chatter : none),
  };
});
vi.mock("@/components/shell/useGrantedPages", () => ({ useGrantedPages: () => state.granted }));

import ScheduledTab from "@/components/settings/ScheduledTab";
import { RelayError } from "@/lib/relay";
import { chatterAccountsQuery } from "@/lib/chatterAccounts";
import { ownerAccountsQuery } from "@/lib/ownerAccounts";
import { makeTestQueryClient, renderWithProviders } from "@/test-utils";

type Roster = { id: string; nickname: string; platform?: string; live_check?: LiveCheckMethod[] }[];
const OF = { id: "acc-o", nickname: "Model A" };
const OF2 = { id: "acc-o2", nickname: "Model B" };
const NOVA = { id: "900539700124344320", nickname: "Nova", platform: "fansly" };
const CANCEL_GRANT: LiveCheckMethod[] = ["cancel_scheduled_mass_message"];

const WHEN = "2099-01-01T10:00:00Z";
const ofRow = (text = "fake queued") => ({ type: "chat", publishDateTime: WHEN, entity: { id: 77, text, userIds: [1] } });
const broadcast = (id: string, text: string) => ({
  type: "chat", publishDateTime: WHEN,
  entity: { id, text, userIds: [], userLists: [], groups: [], price: 0, mediaCount: 0, lockedText: false },
});
const NOVA_SCHEDULES = {
  list: [
    { type: "post", publishDateTime: WHEN, entity: { id: "900546198725955583", text: "a post" } },
    broadcast("900546198725955584", "first broadcast"),
    broadcast("900546198725955585", "second broadcast"),
  ],
};

function renderTab(roster: Roster) {
  const client = makeTestQueryClient();
  client.setQueryData(ownerAccountsQuery("sched-owner").queryKey, {
    accounts: roster.map((a) => ({ is_active: true, has_session: true, color: "#fff", ...a })),
    active_account_id: null,
  });
  return renderWithProviders(<ScheduledTab />, client);
}

const rowOf = async (text: string) => (await screen.findByText(text)).closest("tr") as HTMLElement;

async function confirmCancel(row: HTMLElement) {
  fireEvent.click(within(row).getByRole("button", { name: "Cancel" }));
  const ask = await screen.findByRole("dialog", { name: "Cancel this scheduled send?" });
  fireEvent.click(within(ask).getByRole("button", { name: "Cancel send" }));
}

afterEach(() => {
  cleanup(); vi.clearAllMocks(); vi.restoreAllMocks();
  net.schedules = {}; net.del.mockImplementation(async () => ({ success: true })); state.granted = null; state.chatter = false;
});

describe("ScheduledTab Cancel", () => {
  it("asks first; the dialog's Cancel sends nothing, Cancel send sends today's OnlyFans request plus the row's type", async () => {
    net.schedules = { "acc-o": { list: [ofRow()] } };
    vi.spyOn(window, "confirm").mockImplementation(() => { throw new Error("window.confirm"); });
    renderTab([OF]);
    const row = await rowOf("fake queued");
    fireEvent.click(within(row).getByRole("button", { name: "Cancel" }));
    const ask = await screen.findByRole("dialog", { name: "Cancel this scheduled send?" });
    fireEvent.click(within(ask).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(net.del).not.toHaveBeenCalled();

    await confirmCancel(row);
    await vi.waitFor(() => expect(net.del).toHaveBeenCalledTimes(1));
    expect(net.del.mock.calls).toEqual([["/api/of/v2/messages/queue/77?type=chat", { accountId: "acc-o" }]]);
  });

  it("a granted Fansly broadcast row cancels that exact snowflake with type chat and the Fansly accountId", async () => {
    net.schedules = { "acc-o": { list: [ofRow()] }, [NOVA.id]: NOVA_SCHEDULES };
    renderTab([OF, { ...NOVA, live_check: CANCEL_GRANT }]);
    await confirmCancel(await rowOf("second broadcast"));
    await vi.waitFor(() => expect(net.del).toHaveBeenCalledTimes(1));
    expect(net.del.mock.calls).toEqual([["/api/of/v2/messages/queue/900546198725955585?type=chat", { accountId: NOVA.id }]]);
  });

  it.each<[string, LiveCheckMethod[] | undefined]>([
    ["no grant", undefined],
    ["only the send and schedule grants", ["send_mass_message", "schedule_mass_message"]],
  ])("%s: no Cancel on the Fansly broadcast rows, OnlyFans keeps its Cancel", async (_name, live_check) => {
    net.schedules = { "acc-o": { list: [ofRow()] }, [NOVA.id]: NOVA_SCHEDULES };
    renderTab([OF, { ...NOVA, live_check }]);
    for (const text of ["first broadcast", "second broadcast"]) {
      expect(within(await rowOf(text)).queryByRole("button", { name: "Cancel" })).toBeNull();
    }
    expect(within(await rowOf("fake queued")).getByRole("button", { name: "Cancel" })).toBeEnabled();
  });

  it("a refused cancel reads a sentence, not the Relay's code", async () => {
    const reason = "platform_lacks:cancel_scheduled_mass_message:audience_unknown";
    net.schedules = { [NOVA.id]: NOVA_SCHEDULES };
    net.del.mockImplementation(async () => { throw new RelayError(501, { detail: reason }); });
    renderTab([{ ...NOVA, live_check: CANCEL_GRANT }]);
    await confirmCancel(await rowOf("second broadcast"));
    expect((await screen.findByText(/can't be cancelled here/)).closest("[role=alert]")).not.toBeNull();
    expect(screen.queryByText(reason)).toBeNull();
  });

  it("a chatter's OnlyFans row whose roster entry has no platform key keeps its Cancel", async () => {
    state.chatter = true;
    net.schedules = { "acc-o": { list: [ofRow()] } };
    const client = makeTestQueryClient();
    client.setQueryData(chatterAccountsQuery.queryKey, [
      { account_id: "acc-o", nickname: "Model A", color: "#fff", owner_id: "o1", owner_username: "owner", is_active: true },
    ]);
    renderWithProviders(<ScheduledTab />, client);
    expect(within(await rowOf("fake queued")).getByRole("button", { name: "Cancel" })).toBeEnabled();
  });

  it("busy matches account and id: the other Creator's row with the same id stays enabled", async () => {
    net.schedules = { "acc-o": { list: [ofRow("from A")] }, "acc-o2": { list: [ofRow("from B")] } };
    net.del.mockImplementation(() => new Promise(() => {}));
    renderTab([OF, OF2]);
    const a = await rowOf("from A");
    const b = await rowOf("from B");
    await confirmCancel(a);
    await vi.waitFor(() => expect(within(a).getByRole("button", { name: "Cancel" })).toBeDisabled());
    expect(within(b).getByRole("button", { name: "Cancel" })).toBeEnabled();
  });
});

describe("ScheduledTab table", () => {
  it("lists a send as a table row under the columns", async () => {
    net.schedules = { "acc-o": { list: [ofRow()] } };
    renderTab([OF]);
    expect(screen.getAllByRole("columnheader").map((h) => h.textContent)).toEqual(
      ["Scheduled for", "Creator", "Audience", "Message", "Attachment / Price", "Actions"]);
    const cells = within(await rowOf("fake queued")).getAllByRole("cell").map((c) => c.textContent);
    expect(cells.slice(1, 5)).toEqual(["Model A", "Direct to 1 fan", "fake queued", "--"]);
  });

  it("an OnlyFans row addressed to specific fans reads as today", async () => {
    net.schedules = { "acc-o": { list: [{ type: "chat", publishDateTime: WHEN, entity: { id: 77, text: "to three", userIds: [1, 2, 3] } }] } };
    renderTab([OF]);
    expect(within(await rowOf("to three")).getAllByRole("cell")[2].textContent).toBe("Direct to 3 fans");
  });

  it("a list-addressed Fansly broadcast reads ? for Audience; posts stay out", async () => {
    net.schedules = { [NOVA.id]: NOVA_SCHEDULES };
    renderTab([{ ...NOVA, live_check: CANCEL_GRANT }]);
    const cells = within(await rowOf("first broadcast")).getAllByRole("cell").map((c) => c.textContent);
    expect(cells.slice(1, 5)).toEqual(["Nova", "?", "first broadcast", "--"]);
    expect(screen.queryByText("a post")).toBeNull();
  });

  it("an incomplete response shows the load error with Retry", async () => {
    net.schedules = { [NOVA.id]: { ...NOVA_SCHEDULES, incomplete: true } };
    renderTab([{ ...NOVA, live_check: CANCEL_GRANT }]);
    const alert = (await screen.findByText("Couldn't load scheduled messages.")).closest("[role=alert]") as HTMLElement;
    expect(within(alert).getByRole("button", { name: "Retry" })).toBeInTheDocument();
  });

  it("shows the empty state when nothing is queued", async () => {
    renderTab([OF]);
    expect((await screen.findByText("Nothing queued.")).closest("[data-empty-state]")).not.toBeNull();
  });

  it.each([
    ["every page granted", null, true],
    ["Auto Mass granted", new Set(["/growth/auto-mass"]), true],
    ["Auto Mass not granted", new Set(["/messages-pro"]), false],
  ])("links to Auto Mass for repeats: %s", (_name, granted, shown) => {
    state.granted = granted;
    renderTab([OF]);
    const link = screen.queryByRole("link", { name: /Auto Mass/ });
    expect(!!link).toBe(shown);
    if (link) expect(link).toHaveAttribute("href", "/growth/auto-mass");
  });
});
