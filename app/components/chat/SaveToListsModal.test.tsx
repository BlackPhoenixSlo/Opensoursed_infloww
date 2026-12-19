import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

const { relayGet, relayPost, relayDelete } = vi.hoisted(() => ({ relayGet: vi.fn(), relayPost: vi.fn(), relayDelete: vi.fn() }));
vi.mock("@/lib/relay", async (orig) => ({
  ...(await orig<typeof import("@/lib/relay")>()),
  relay: { get: relayGet, post: relayPost, delete: relayDelete, put: vi.fn(), patch: vi.fn() },
}));
vi.mock("@/hooks/useAccounts", () => ({
  useAccountLabel: (id?: string | null) => id ?? "",
  useAccounts: () => ({ isSuccess: true, isPending: false, isLoading: false, isError: false, data: { accounts: [], active_account_id: null } }),
}));
vi.mock("@/hooks/useFan", () => ({
  useFan: () => ({ data: { id: 7, tags: [], custom_nickname: null, notes: null }, isLoading: false, update: { mutate: vi.fn(), isPending: false } }),
}));
vi.mock("@/hooks/useMassExclude", () => ({
  useMassExclude: () => ({ isOn: false, isLoading: false, toggle: vi.fn() }),
}));
vi.mock("@/hooks/useFanInsights", () => ({ useFanInsights: () => ({ data: undefined }) }));
vi.mock("@/hooks/useFanPpvHistory", () => ({
  useFanPpvHistory: () => ({ data: { items: [], summary: null, currency: "USD" }, isLoading: false }),
}));
vi.mock("@/hooks/useFanChatMedia", () => ({
  useFanChatMedia: () => ({ data: { pages: [] }, isLoading: false, fetchNextPage: vi.fn(), hasNextPage: false }),
}));
vi.mock("./PersonaClaims", () => ({ PersonaClaims: () => null }));
vi.mock("@/hooks/useAccountRow", async (orig) => ({ ...(await orig<object>()), useAccountCan: () => true }));

import { ofUserFullKey, type OFListState } from "@/hooks/useOFUser";
import { FanDrawer } from "./FanDrawer";
import { SaveToListsModal } from "./SaveToListsModal";

const ACCT = "101";
const CHAT = {
  withUser: { id: 7, name: "Fan Seven", username: "fan7", avatar: null, displayName: "", notice: "" },
} as never;

const STATES: OFListState[] = [
  { id: 1, type: "custom", name: "Auto_Exclude", hasUser: false, canAddUser: true },
  { id: 2, type: "custom", name: "DNI", hasUser: true, canAddUser: true },
  { id: "following", type: "following", name: "Following", hasUser: true, canAddUser: false },
  { id: 4, type: "custom", name: "Hidden", hasUser: false, canAddUser: false },
];
const LISTS = [
  { id: 1, name: "Auto_Exclude", usersCount: 19, postsCount: 8, users: [{ id: 11, name: "U2" }, { id: 12, name: "Alma" }, { id: 13, name: "Mara" }] },
  { id: 2, name: "DNI", usersCount: 5, postsCount: 0, users: [] },
  { id: "following", name: "Following", usersCount: 0 },
];

let qc: QueryClient;
let server: OFListState[];
function Wrap({ children }: { children: ReactNode }) {
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
}

const modal = (onClose = vi.fn()) => {
  qc.setQueryData(ofUserFullKey(ACCT, 7), { id: 7, listsStates: STATES });
  render(<SaveToListsModal accountId={ACCT} fanId={7} onClose={onClose} />, { wrapper: Wrap });
  return { user: userEvent.setup(), onClose, dialog: screen.getByRole("dialog", { name: "Save to lists" }) };
};
const row = (name: string) => screen.getByRole("checkbox", { name: new RegExp(`^${name}`) });

beforeEach(() => {
  vi.stubGlobal("matchMedia", (q: string) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} }));
  qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  server = STATES.map((l) => ({ ...l }));
  relayGet.mockReset();
  relayPost.mockReset();
  relayDelete.mockReset();
  relayGet.mockImplementation((path: string) => {
    if (path.startsWith("/api/of/v2/lists?")) return Promise.resolve({ list: LISTS, hasMore: false });
    if (path === "/api/of/v2/users/7") return Promise.resolve({ id: 7, listsStates: server });
    return Promise.resolve({});
  });
  relayPost.mockImplementation((path: string) => {
    const m = /^\/api\/of\/v2\/lists\/([^/]+)\/users\/7$/.exec(path);
    if (m) server = server.map((l) => (String(l.id) === m[1] ? { ...l, hasUser: true } : l));
    return Promise.resolve(path === "/api/of/v2/lists" ? { id: 9, name: "VIP" } : {});
  });
  relayDelete.mockResolvedValue({});
});
afterEach(() => { cleanup(); qc.clear(); window.localStorage.clear(); });

describe("SaveToListsModal", () => {
  it("lists the fan's lists with counts, checked from listsStates; OF's own lists and lists that can't take the fan are disabled", async () => {
    const { dialog } = modal();
    expect(within(dialog).getAllByRole("checkbox").map((b) => b.getAttribute("aria-checked"))).toEqual(["false", "true", "true", "false"]);
    expect(row("Auto_Exclude")).not.toBeDisabled();
    expect(row("DNI")).not.toBeDisabled();
    expect(row("Following")).toBeDisabled();
    expect(row("Hidden")).toBeDisabled();
    expect(await within(dialog).findByText("19 users · 8 posts")).toBeTruthy();
    expect(within(dialog).getByText("5 users")).toBeTruthy();
    expect(within(dialog).getByText("empty")).toBeTruthy();
    expect(within(row("Auto_Exclude")).getByText("Al")).toBeTruthy();
    expect(within(dialog).getByRole("button", { name: "New list" })).toBeTruthy();
    expect(within(dialog).getByRole("button", { name: "Close" })).toBeTruthy();
  });

  it("a row toggle sends one POST, flips the row and invalidates the fan, folders and lists caches", async () => {
    qc.setQueryData(ofUserFullKey(ACCT, 7), { id: 7, listsStates: STATES });
    const invalidate = vi.spyOn(qc, "invalidateQueries");
    const { user } = modal();
    await user.click(row("Auto_Exclude"));
    await waitFor(() => expect(row("Auto_Exclude").getAttribute("aria-checked")).toBe("true"));
    expect(relayPost.mock.calls.filter(([p]) => String(p).includes("/users/"))).toEqual([["/api/of/v2/lists/1/users/7", undefined, { accountId: ACCT }]]);
    expect(relayDelete).not.toHaveBeenCalled();
    await waitFor(() => {
      const keys = invalidate.mock.calls.map(([f]) => f?.queryKey);
      expect(keys).toContainEqual(["of-user", ACCT, 7]);
      expect(keys).toContainEqual(["chat-folders", ACCT]);
      expect(keys).toContainEqual(["fan-lists", ACCT]);
    });
  });

  it("a double click while the write is in flight sends exactly one POST", async () => {
    let land!: () => void;
    relayPost.mockImplementationOnce(() => new Promise((res) => { land = () => res({}); }));
    const { user } = modal();
    await user.click(row("Auto_Exclude"));
    await user.click(row("Auto_Exclude"));
    expect(relayPost).toHaveBeenCalledTimes(1);
    expect(row("Auto_Exclude").getAttribute("aria-checked")).toBe("true");
    land();
    await waitFor(() => expect(row("Auto_Exclude").getAttribute("aria-busy")).toBeNull());
    expect(relayPost).toHaveBeenCalledTimes(1);
    expect(relayDelete).not.toHaveBeenCalled();
  });

  it("a failed remove reverts the row and shows the error", async () => {
    relayDelete.mockRejectedValueOnce(new Error("boom"));
    const { user, dialog } = modal();
    await user.click(row("DNI"));
    expect(relayDelete).toHaveBeenCalledWith("/api/of/v2/lists/2/users/7", { accountId: ACCT });
    expect(await within(dialog).findByText("Could not remove from DNI: boom")).toBeTruthy();
    expect(row("DNI").getAttribute("aria-checked")).toBe("true");
  });

  it("search filters rows by name", async () => {
    const { user, dialog } = modal();
    await user.click(within(dialog).getByRole("button", { name: "Search" }));
    await user.type(within(dialog).getByRole("textbox", { name: "Search" }), "dn");
    expect(within(dialog).getAllByRole("checkbox").map((b) => b.textContent)).toEqual([expect.stringContaining("DNI")]);
  });

  it("+ New list creates the list, then adds the fan to it", async () => {
    const { user, dialog } = modal();
    await user.click(within(dialog).getByRole("button", { name: "New list" }));
    await user.type(within(dialog).getByRole("textbox", { name: "List name" }), "VIP{Enter}");
    await waitFor(() => expect(relayPost).toHaveBeenCalledWith("/api/of/v2/lists/9/users/7", undefined, { accountId: ACCT }));
    expect(relayPost.mock.calls[0]).toEqual(["/api/of/v2/lists", { name: "VIP" }, { accountId: ACCT }]);
    await waitFor(() => expect(row("VIP").getAttribute("aria-checked")).toBe("true"));
  });

  it("+ New list with no id in the answer refetches the lists and adds the fan to the new row, never to undefined", async () => {
    let made = false;
    relayPost.mockImplementation((path: string) => {
      if (path === "/api/of/v2/lists") made = true;
      return Promise.resolve({});
    });
    relayGet.mockImplementation((path: string) => {
      if (path.startsWith("/api/of/v2/lists?")) {
        return Promise.resolve({ list: made ? [...LISTS, { id: 77, name: "Whales proof", usersCount: 0 }] : LISTS, hasMore: false });
      }
      return Promise.resolve({});
    });
    const { user, dialog } = modal();
    await user.click(within(dialog).getByRole("button", { name: "New list" }));
    await user.type(within(dialog).getByRole("textbox", { name: "List name" }), "Whales proof{Enter}");
    await waitFor(() => expect(relayPost).toHaveBeenCalledWith("/api/of/v2/lists/77/users/7", undefined, { accountId: ACCT }));
    await waitFor(() => expect(row("Whales proof").getAttribute("aria-checked")).toBe("true"));
    await user.click(row("Whales proof"));
    await waitFor(() => expect(relayDelete).toHaveBeenCalledWith("/api/of/v2/lists/77/users/7", { accountId: ACCT }));
    expect([...relayPost.mock.calls, ...relayDelete.mock.calls].map(([p]) => String(p)).filter((p) => p.includes("undefined"))).toEqual([]);
  });

  it("+ New list with no id anywhere shows an error and sends no write", async () => {
    relayPost.mockResolvedValue({});
    const { user, dialog } = modal();
    await user.click(within(dialog).getByRole("button", { name: "New list" }));
    await user.type(within(dialog).getByRole("textbox", { name: "List name" }), "Whales proof{Enter}");
    expect(await within(dialog).findByRole("alert")).toBeTruthy();
    expect(relayPost.mock.calls.map(([p]) => p)).toEqual(["/api/of/v2/lists"]);
    expect(within(dialog).queryByRole("checkbox", { name: /^Whales proof/ })).toBeNull();
  });

  it("a custom list the fan isn't in (missing from listsStates) comes from the folders, unchecked, and a click adds the fan", async () => {
    relayGet.mockImplementation((path: string) => {
      if (path.startsWith("/api/of/v2/chats/folders")) return Promise.resolve({ list: [{ id: 60, name: "Whales", canAddUsers: true, users: [{ id: 8 }] }] });
      if (path.startsWith("/api/of/v2/lists?")) return Promise.resolve({ list: LISTS, hasMore: false });
      return Promise.resolve({});
    });
    const { user } = modal();
    const whales = await screen.findByRole("checkbox", { name: /^Whales/ });
    expect(whales.getAttribute("aria-checked")).toBe("false");
    await user.click(whales);
    await waitFor(() => expect(relayPost).toHaveBeenCalledWith("/api/of/v2/lists/60/users/7", undefined, { accountId: ACCT }));
  });

  it("shows loading while the fan's lists load and the error when they fail; Create and folder rows wait for the lists", async () => {
    let fan!: { reject: (e: Error) => void };
    relayGet.mockImplementation((path: string) => {
      if (path === "/api/of/v2/users/7") return new Promise((_res, reject) => { fan = { reject }; });
      if (path.startsWith("/api/of/v2/chats/folders")) return Promise.resolve({ list: [{ id: 60, name: "Whales", canAddUsers: true, users: [] }] });
      if (path.startsWith("/api/of/v2/lists?")) return Promise.resolve({ list: LISTS, hasMore: false });
      return Promise.resolve({});
    });
    render(<SaveToListsModal accountId={ACCT} fanId={7} onClose={vi.fn()} />, { wrapper: Wrap });
    const user = userEvent.setup();
    const dialog = screen.getByRole("dialog", { name: "Save to lists" });
    expect(within(dialog).getByText("Loading lists…")).toBeTruthy();
    await user.click(within(dialog).getByRole("button", { name: "New list" }));
    await user.type(within(dialog).getByRole("textbox", { name: "List name" }), "VIP{Enter}");
    expect(within(dialog).getByRole("button", { name: "Create" })).toBeDisabled();
    await waitFor(() => expect(relayGet.mock.calls.map(([p]) => String(p))).toContainEqual(expect.stringMatching(/^\/api\/of\/v2\/chats\/folders/)));
    expect(within(dialog).queryByRole("checkbox", { name: /^Whales/ })).toBeNull();
    fan.reject(new Error("OF down"));
    expect(await within(dialog).findByText("Could not load lists: OF down")).toBeTruthy();
    expect(within(dialog).queryByRole("checkbox", { name: /^Whales/ })).toBeNull();
    expect(relayPost).not.toHaveBeenCalled();
  });

  it("+ New list with no id never picks an existing list that shares the name", async () => {
    relayPost.mockResolvedValue({});
    relayGet.mockImplementation((path: string) => {
      if (path.startsWith("/api/of/v2/chats/folders")) return Promise.resolve({ list: [{ id: 70, name: "Whales", canAddUsers: true, users: [] }] });
      if (path.startsWith("/api/of/v2/lists?")) return Promise.resolve({ list: [...LISTS, { id: 70, name: "Whales" }], hasMore: false });
      return Promise.resolve({});
    });
    const { user, dialog } = modal();
    await screen.findByRole("checkbox", { name: /^Whales/ });
    await user.click(within(dialog).getByRole("button", { name: "New list" }));
    await user.type(within(dialog).getByRole("textbox", { name: "List name" }), "Whales{Enter}");
    expect(await within(dialog).findByText("Could not create Whales: no list id came back")).toBeTruthy();
    expect(relayPost.mock.calls.map(([p]) => p)).toEqual(["/api/of/v2/lists"]);
  });

  it("Close and Esc close", async () => {
    const { user, onClose, dialog } = modal();
    await user.click(within(dialog).getByRole("button", { name: "Close" }));
    expect(onClose).toHaveBeenCalledTimes(1);
    await user.keyboard("{Escape}");
    expect(onClose).toHaveBeenCalledTimes(2);
  });
});

describe("FanDrawer Lists card gear", () => {
  it("opens Save to lists with the fan's lists; a toggle updates the card's chips", async () => {
    qc.setQueryData(ofUserFullKey(ACCT, 7), { id: 7, listsStates: STATES });
    const user = userEvent.setup();
    render(<FanDrawer open onClose={vi.fn()} accountId={ACCT} fanId={7} chat={CHAT} />, { wrapper: Wrap });
    const card = screen.getByRole("heading", { name: "Lists" }).closest("section")!;
    expect(within(card).queryByText("Auto_Exclude")).toBeNull();
    await user.click(within(card).getByRole("button", { name: "Lists settings" }));
    const dialog = await screen.findByRole("dialog", { name: "Save to lists" });
    expect(within(dialog).getByRole("checkbox", { name: /^DNI/ }).getAttribute("aria-checked")).toBe("true");
    await user.click(within(dialog).getByRole("checkbox", { name: /^Auto_Exclude/ }));
    await waitFor(() => expect(within(card).getByText("Auto_Exclude")).toBeTruthy());
  });

  it.each([[true, true], [true, false], [false, true], [false, false]])("Close and Esc leave the panel open (pinned %s, desktop %s)", async (pinned, wide) => {
    vi.stubGlobal("matchMedia", (q: string) => ({ matches: wide, media: q, addEventListener() {}, removeEventListener() {} }));
    qc.setQueryData(ofUserFullKey(ACCT, 7), { id: 7, listsStates: STATES });
    const onClose = vi.fn();
    const user = userEvent.setup();
    render(<FanDrawer pinned={pinned} open onClose={onClose} accountId={ACCT} fanId={7} chat={CHAT} />, { wrapper: Wrap });
    await user.click(screen.getByRole("button", { name: "Lists settings" }));
    await user.click(within(await screen.findByRole("dialog", { name: "Save to lists" })).getByRole("button", { name: "Close" }));
    await user.click(screen.getByRole("button", { name: "Lists settings" }));
    await screen.findByRole("dialog", { name: "Save to lists" });
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog", { name: "Save to lists" })).toBeNull();
    expect(screen.getByRole("heading", { name: "Lists" })).toBeTruthy();
    expect(onClose).not.toHaveBeenCalled();
  });

  it("switching to another fan closes the modal", async () => {
    qc.setQueryData(ofUserFullKey(ACCT, 7), { id: 7, listsStates: STATES });
    const user = userEvent.setup();
    const view = render(<FanDrawer open onClose={vi.fn()} accountId={ACCT} fanId={7} chat={CHAT} />, { wrapper: Wrap });
    await user.click(screen.getByRole("button", { name: "Lists settings" }));
    await screen.findByRole("dialog", { name: "Save to lists" });
    view.rerender(<FanDrawer open onClose={vi.fn()} accountId={ACCT} fanId={8} chat={CHAT} />);
    expect(screen.queryByRole("dialog", { name: "Save to lists" })).toBeNull();
  });

  it("a remove sends one DELETE, unchecks the row and drops the chip", async () => {
    qc.setQueryData(ofUserFullKey(ACCT, 7), { id: 7, listsStates: STATES });
    relayDelete.mockImplementation((path: string) => {
      const m = /^\/api\/of\/v2\/lists\/([^/]+)\/users\/7$/.exec(path);
      if (m) server = server.map((l) => (String(l.id) === m[1] ? { ...l, hasUser: false } : l));
      return Promise.resolve({});
    });
    const user = userEvent.setup();
    render(<FanDrawer open onClose={vi.fn()} accountId={ACCT} fanId={7} chat={CHAT} />, { wrapper: Wrap });
    const card = screen.getByRole("heading", { name: "Lists" }).closest("section")!;
    expect(within(card).getByText("DNI")).toBeTruthy();
    await user.click(within(card).getByRole("button", { name: "Lists settings" }));
    const dialog = await screen.findByRole("dialog", { name: "Save to lists" });
    await user.click(within(dialog).getByRole("checkbox", { name: /^DNI/ }));
    await waitFor(() => expect(within(card).queryByText("DNI")).toBeNull());
    expect(within(dialog).getByRole("checkbox", { name: /^DNI/ }).getAttribute("aria-checked")).toBe("false");
    expect(relayDelete.mock.calls).toEqual([["/api/of/v2/lists/2/users/7", { accountId: ACCT }]]);
    expect(relayPost).not.toHaveBeenCalled();
  });

  it("custom list chips show an x button on hover that drops the fan from the list; OF auto lists do not", async () => {
    qc.setQueryData(ofUserFullKey(ACCT, 7), { id: 7, listsStates: STATES });
    relayDelete.mockImplementation((path: string) => {
      const m = /^\/api\/of\/v2\/lists\/([^/]+)\/users\/7$/.exec(path);
      if (m) server = server.map((l) => (String(l.id) === m[1] ? { ...l, hasUser: false } : l));
      return Promise.resolve({});
    });
    const user = userEvent.setup();
    render(<FanDrawer open onClose={vi.fn()} accountId={ACCT} fanId={7} chat={CHAT} />, { wrapper: Wrap });
    const card = screen.getByRole("heading", { name: "Lists" }).closest("section")!;
    expect(within(card).queryByRole("button", { name: "Remove from Following" })).toBeNull();
    const dropBtn = within(card).getByRole("button", { name: "Remove from DNI" });
    expect(dropBtn.className).toContain("opacity-0");
    expect(dropBtn.className).toContain("group-hover:opacity-100");
    await user.click(dropBtn);
    await waitFor(() => expect(within(card).queryByText("DNI")).toBeNull());
    expect(within(card).getByText("Following")).toBeTruthy();
    expect(relayDelete.mock.calls).toEqual([["/api/of/v2/lists/2/users/7", { accountId: ACCT }]]);
  });

  it("a failed chip drop keeps the chip, shows an alert, and clears on fan switch", async () => {
    qc.setQueryData(ofUserFullKey(ACCT, 7), { id: 7, listsStates: STATES });
    qc.setQueryData(ofUserFullKey(ACCT, 8), { id: 8, listsStates: STATES });
    relayDelete.mockRejectedValueOnce(new Error("OF said no"));
    const user = userEvent.setup();
    const view = render(<FanDrawer open onClose={vi.fn()} accountId={ACCT} fanId={7} chat={CHAT} />, { wrapper: Wrap });
    const card = screen.getByRole("heading", { name: "Lists" }).closest("section")!;
    await user.click(within(card).getByRole("button", { name: "Remove from DNI" }));
    expect((await within(card).findByRole("alert")).textContent).toContain("Could not remove from DNI: OF said no");
    expect(within(card).getByText("DNI")).toBeTruthy();
    view.rerender(<FanDrawer open onClose={vi.fn()} accountId={ACCT} fanId={8} chat={CHAT} />);
    expect(within(card).queryByRole("alert")).toBeNull();
  });
});
