import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import type { FeatureFlags } from "@/lib/appliedSettings";
import type { FanId } from "@/lib/fanId";
import { FanvueReadsProvider, type FanvueReads, type ListsResp, type ListUsersResp, type PageParams, type ReadName } from "@/lib/fanvueReads";
import { fixtureFanvueReads, type FixtureOverrides, type FixtureState } from "@/lib/fanvueFixtures";
import { relay, RelayError } from "@/lib/relay";
import type { AccountMeta } from "@/lib/relayTypes";
import { renderWithProviders } from "@/test-utils";

import { fanvueListView } from "./fanvueListView";
import { buildListsQuery, buildMembersQuery, LISTS_FIND_PAGES, LISTS_PAGE, LISTS_STATE, MEMBERS_INITIAL, MEMBERS_PAGE, membersMore, type MembersView } from "./listsView";

vi.mock("@/lib/plugins.generated.register", () => ({ PLUGINS: [] }));

const nav = vi.hoisted(() => {
  const go = (write: "replaceState" | "pushState") => (url: string) => {
    window.history[write](null, "", url);
    window.dispatchEvent(new PopStateEvent("popstate"));
  };
  return { replace: vi.fn(go("replaceState")), push: vi.fn(go("pushState")) };
});
vi.mock("next/navigation", async () => {
  const { useSyncExternalStore } = await import("react");
  const subscribe = (cb: () => void) => {
    window.addEventListener("popstate", cb);
    return () => window.removeEventListener("popstate", cb);
  };
  return {
    usePathname: () => useSyncExternalStore(subscribe, () => window.location.pathname),
    useRouter: () => nav,
    useSearchParams: () => new URLSearchParams(useSyncExternalStore(subscribe, () => window.location.search)),
    notFound: () => {
      throw new Error("NEXT_NOT_FOUND");
    },
    redirect: (to: string) => {
      throw new Error(`NEXT_REDIRECT ${to}`);
    },
  };
});

const flags: FeatureFlags = withFlags({ fansly_manager: true, fanvue_manager: true });
vi.mock("@/components/shell/useFlags", () => ({ useFlags: () => flags }));

const acct = (id: string, nickname: string): AccountMeta =>
  ({ id, nickname, platform: "fanvue", has_session: true, is_active: true, proxy_down: false });
const accounts = [acct("fv-a", "Creator A")];
vi.mock("@/hooks/useAccounts", () => ({
  useAccounts: () => ({ isSuccess: true, data: { accounts } }),
  useActiveAccounts: () => accounts,
}));
vi.mock("@/components/shell/useGrantedPages", () => ({ useGrantedPages: () => null }));
vi.mock("@/components/ui/AccountAvatarPicture", () => ({ AccountAvatarPicture: () => null }));

import Layout from "@/app/fanvue-manager/layout";
import Page from "@/app/fanvue-manager/[section]/[[...path]]/page";
import { withFlags } from "@/test-support/flags";

let overrides: FixtureOverrides = {};
let listsImpl: ((p?: PageParams) => Promise<ListsResp>) | null = null;
let usersImpl: ((id: FanId, p?: PageParams) => Promise<ListUsersResp>) | null = null;
let spied: Record<ReadName, Mock> | null = null;
const factory = (): FanvueReads => {
  if (!spied) {
    const base = { ...fixtureFanvueReads(overrides), ...(listsImpl ? { lists: listsImpl } : {}), ...(usersImpl ? { listUsers: usersImpl } : {}) };
    spied = Object.fromEntries(Object.entries(base).map(([k, f]) => [k, vi.fn(f)])) as unknown as Record<ReadName, Mock>;
  }
  return spied as unknown as FanvueReads;
};
const reads = () => spied!;

const stubDesktop = () =>
  vi.stubGlobal("matchMedia", (q: string) => ({
    matches: q === "(min-width: 1024px)", media: q, addEventListener() {}, removeEventListener() {},
  }));

let fetchSpy: Mock;
beforeEach(() => {
  overrides = {};
  spied = null;
  listsImpl = null;
  usersImpl = null;
  fetchSpy = vi.fn(() => Promise.reject(new Error("a Manager page called fetch")));
  vi.stubGlobal("fetch", fetchSpy);
  stubDesktop();
});
afterEach(() => {
  expect(fetchSpy).not.toHaveBeenCalled();
  cleanup();
  vi.unstubAllGlobals();
});

async function openRoute(url: string) {
  window.history.replaceState(null, "", url);
  const u = new URL(url, "http://localhost");
  const [section, ...path] = u.pathname.split("/").slice(2);
  const page = await Page({ params: Promise.resolve({ section, path }), searchParams: Promise.resolve({}) });
  return renderWithProviders(<FanvueReadsProvider factory={factory}><Layout>{page}</Layout></FanvueReadsProvider>);
}

const LISTS = "/fanvue-manager/lists";
const SMART = "700000000300005";
const CUSTOM = "700000000300001";
const DYNAMIC = "platform_lacks:dynamic_lists";
const region = (name: string) => screen.getByRole("region", { name });
const names = () => within(region("Lists")).getAllByRole("link").map((a) => a.textContent);
const fans = () => within(region("List members")).getAllByText(/^([A-Z][a-z]+ [A-Z]\.|Synthetic fan \d+)$/).map((e) => e.textContent);
const noRefresh = (m: Mock) => expect(JSON.stringify(m.mock.calls)).not.toContain("refresh");
const synthLists = (n: number, from: number) => Array.from({ length: n }, (_, i) => ({
  id: 700000000309000 + from + i, type: "custom" as const, name: `Synthetic list ${String(from + i).padStart(3, "0")}`, usersCount: 1,
}));
const synthFans = (n: number, from: number) => Array.from({ length: n }, (_, i) => ({
  id: 700000000009000 + from + i, name: `Synthetic fan ${from + i}`, username: `synthetic_${from + i}`,
}));
const describedAs = (el: HTMLElement, reason: string) => {
  expect(el).toHaveAttribute("aria-disabled", "true");
  expect(el).toHaveAttribute("data-oi-reason", reason);
  expect(el).toHaveAccessibleDescription(el.getAttribute("title")!);
  expect(el.getAttribute("title")).not.toMatch(/platform_lacks:|not wired:|not_built/);
};

describe("Lists", () => {
  it("lists every list by name with type and size; the read matches buildQuery", async () => {
    await openRoute(LISTS);
    expect(await screen.findByText("Subscribers")).toBeInTheDocument();
    expect(names()).toEqual([
      "Auto-renewing", "Big tippers", "Custom buyers", "Expired", "Muted", "New this week", "Subscribers", "VIP whales",
    ]);
    expect(screen.getByText("8 shown · 4 smart · 4 custom")).toBeInTheDocument();
    const subs = screen.getByRole("link", { name: "Subscribers" });
    expect(subs).toHaveAttribute("href", `/fanvue-manager/lists/${SMART}`);
    expect(within(subs.closest("li")!).getByText("12 members")).toBeInTheDocument();
    expect(within(subs.closest("li")!).getByText("Smart")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "VIP whales" })).toHaveAttribute("href", `/fanvue-manager/lists/custom/${CUSTOM}`);
    expect(reads().lists.mock.calls).toEqual(buildListsQuery(LISTS_STATE).map((p) => [p]));
    expect(reads().listUsers).not.toHaveBeenCalled();
    noRefresh(reads().lists);
  });

  it("type filter, name search and sort narrow and order the rows without reading again", async () => {
    await openRoute(LISTS);
    await screen.findByText("Subscribers");
    await userEvent.click(screen.getByRole("radio", { name: "Smart" }));
    expect(names()).toEqual(["Auto-renewing", "Expired", "Muted", "Subscribers"]);
    await userEvent.click(screen.getByRole("radio", { name: "Most members" }));
    expect(names()).toEqual(["Subscribers", "Auto-renewing", "Expired", "Muted"]);
    await userEvent.click(screen.getByRole("radio", { name: "Custom" }));
    expect(names()).toEqual(["VIP whales", "Big tippers", "Custom buyers", "New this week"]);
    await userEvent.type(screen.getByRole("textbox", { name: "Search lists" }), "buyers");
    expect(names()).toEqual(["Custom buyers"]);
    await userEvent.click(screen.getByRole("radio", { name: "Smart" }));
    expect(screen.getByText("No lists match these filters.")).toBeInTheDocument();
    expect(reads().lists).toHaveBeenCalledTimes(1);
    expect(reads().lists.mock.calls).toEqual(buildListsQuery(LISTS_STATE).map((p) => [p]));
  });

  it("Load more reads the next page from buildQuery and the filters cover every loaded page", async () => {
    listsImpl = async (p) => ({ list: synthLists(p?.offset ? 2 : LISTS_PAGE, p?.offset ?? 0), hasMore: !p?.offset });
    await openRoute(LISTS);
    await screen.findByText("Synthetic list 000");
    expect(names()).toHaveLength(LISTS_PAGE);
    expect(screen.getByText(/Filters apply to the 50 loaded\. Load more for the rest\./)).toBeInTheDocument();
    await userEvent.type(screen.getByRole("textbox", { name: "Search lists" }), "05");
    await userEvent.click(screen.getByRole("button", { name: "Load more" }));
    expect(await screen.findByText("Synthetic list 051")).toBeInTheDocument();
    expect(reads().lists.mock.calls).toEqual(buildListsQuery({ ...LISTS_STATE, loaded: 2 }).map((p) => [p]));
    expect(names()).toEqual(["Synthetic list 005", "Synthetic list 050", "Synthetic list 051"]);
    expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
  });

  it("Create list, Rename and Delete are live; New smart list is greyed for dynamic lists", async () => {
    await openRoute(LISTS);
    await screen.findByText("Subscribers");
    const writes = [
      screen.getByRole("button", { name: /^Create list/ }),
      ...screen.getAllByRole("button", { name: /^Rename/ }),
      ...screen.getAllByRole("button", { name: /^Delete/ }),
    ];
    expect(writes).toHaveLength(9);
    for (const b of writes) expect(b).not.toHaveAttribute("aria-disabled");
    const smart = screen.getByRole("button", { name: /^New smart list/ });
    describedAs(smart, DYNAMIC);
    await userEvent.click(smart);
    expect(screen.getByRole("status")).toHaveTextContent("Fanvue's official API doesn't offer this");
  });

  it("a dynamic-lists gap from the relay shows greyed with its reason; no gap, no note", async () => {
    listsImpl = async () => ({ hasMore: false, gaps: [DYNAMIC, "not_a_lack"], list: [
      { id: 700000000300001, type: "custom", name: "VIP whales", usersCount: 2 },
      { id: 700000000300009, type: "smart", name: "Expired subscribers", usersCount: 1 },
      { id: 700000000300010, type: "smart", name: "Spent more than $50", usersCount: 3 },
    ] });
    await openRoute(LISTS);
    expect(await screen.findByText("Spent more than $50")).toBeInTheDocument();
    expect(names()).toEqual(["Expired subscribers", "Spent more than $50", "VIP whales"]);
    const notes = within(region("Lists")).getAllByText(/Fanvue's official API doesn't offer/);
    expect(notes).toHaveLength(1);
    expect(notes[0]).toHaveAttribute("data-oi-reason", DYNAMIC);
    expect(notes[0]).toHaveAttribute("aria-disabled", "true");
    cleanup();
    spied = null;
    listsImpl = null;
    await openRoute(LISTS);
    await screen.findByText("Subscribers");
    expect(within(region("Lists")).queryByText(/Fanvue's official API doesn't offer/)).toBeNull();
  });

  it("built-in lists show no Rename or Delete", async () => {
    await openRoute(LISTS);
    const li = (await screen.findByRole("link", { name: "Subscribers" })).closest("li")!;
    expect(within(li).queryByRole("button")).toBeNull();
  });
});

describe("Lists: every read state", () => {
  const openWith = (state: FixtureState) => {
    overrides = { lists: state };
    return openRoute(LISTS);
  };

  it("a skeleton while it loads", async () => {
    await openWith("loading");
    await waitFor(() => expect(reads().lists).toHaveBeenCalled());
    expect(region("Lists").querySelector("[data-loading]")).toBeInTheDocument();
  });

  it("its own empty line", async () => {
    await openWith("empty");
    expect(await within(region("Lists")).findByText("No lists yet.")).toBeInTheDocument();
  });

  it("error, and Retry reads again with the same args and no refresh", async () => {
    await openWith("error");
    expect(await screen.findByText("Couldn't load lists.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(reads().lists).toHaveBeenCalledTimes(2));
    const [a, b] = reads().lists.mock.calls;
    expect(b).toEqual(a);
    noRefresh(reads().lists);
  });

  it("a read the Official API lacks greys the list, search, filter and sort with its reason", async () => {
    await openWith({ lacks: "lists_gap" });
    expect((await screen.findAllByText("Fanvue's official API doesn't offer this", { selector: '[data-oi-reason="platform_lacks:lists_gap"] > p' }))[0]).toBeInTheDocument();
    const greyed = [region("Lists"), screen.getByRole("textbox", { name: "Search lists" }), ...screen.getAllByRole("radio")];
    expect(greyed).toHaveLength(7);
    for (const el of greyed) describedAs(el, "platform_lacks:lists_gap");
    await userEvent.click(screen.getByRole("radio", { name: "Smart" }));
    expect(screen.getByRole("radio", { name: "All" })).toHaveAttribute("aria-checked", "true");
    await userEvent.type(screen.getByRole("textbox", { name: "Search lists" }), "x");
    expect(screen.getByRole("textbox", { name: "Search lists" })).toHaveValue("");
    expect(reads().lists).toHaveBeenCalledTimes(1);
  });

  it("a gone connection shows the relink panel", async () => {
    await openWith("relink");
    expect(await screen.findByText("This creator's Fanvue connection needs to be linked again.")).toBeInTheDocument();
    expect(screen.queryByText("Retry")).not.toBeInTheDocument();
  });
});

describe("List members", () => {
  it("a built-in list opens its members from /lists/{id}/users; reads match buildQuery", async () => {
    await openRoute(`${LISTS}/${SMART}`);
    expect(await screen.findByText("Marcus D.")).toBeInTheDocument();
    const section = region("List members");
    expect(within(section).getByRole("heading", { name: "Subscribers" })).toBeInTheDocument();
    expect(within(section).getByText("Smart")).toBeInTheDocument();
    expect(within(section).getByText("12 members")).toBeInTheDocument();
    expect(fans()).toEqual(["Marcus D.", "Owen K.", "Theo R.", "Rafael M.", "Jake W.", "Henry B."]);
    expect(screen.getByText("@marcus_tx")).toBeInTheDocument();
    expect(within(section).queryByRole("button")).toBeNull();
    expect(reads().lists.mock.calls).toEqual([[{ limit: LISTS_PAGE, offset: 0 }]]);
    expect(reads().listUsers.mock.calls).toEqual(buildMembersQuery(MEMBERS_INITIAL).map((p) => [SMART, p]));
    expect(screen.getByRole("link", { name: "← Lists" })).toHaveAttribute("href", LISTS);
    noRefresh(reads().lists);
    noRefresh(reads().listUsers);
  });

  it("a custom list opens the same body; Add members and Remove are live", async () => {
    await openRoute(`${LISTS}/custom/${CUSTOM}`);
    expect(await screen.findByText("Marcus D.")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "VIP whales" })).toBeInTheDocument();
    const writes = [screen.getByRole("button", { name: /^Add members/ }), ...screen.getAllByRole("button", { name: /^Remove/ })];
    expect(writes).toHaveLength(7);
    for (const b of writes) expect(b).not.toHaveAttribute("aria-disabled");
    expect(reads().listUsers.mock.calls).toEqual([[CUSTOM, { limit: MEMBERS_PAGE, offset: 0 }]]);
  });

  it("Load more reads the next members page from buildQuery", async () => {
    usersImpl = async (_id, p) => synthFans(p?.offset ? 3 : MEMBERS_PAGE, p?.offset ?? 0);
    await openRoute(`${LISTS}/${SMART}`);
    await screen.findByText("Synthetic fan 0");
    expect(fans()).toHaveLength(MEMBERS_PAGE);
    await userEvent.click(screen.getByRole("button", { name: "Load more" }));
    expect(await screen.findByText("Synthetic fan 52")).toBeInTheDocument();
    expect(reads().listUsers.mock.calls).toEqual(buildMembersQuery(fanvueListView<MembersView>(MEMBERS_INITIAL, membersMore(1))).map((p) => [SMART, p]));
    expect(fans()).toHaveLength(MEMBERS_PAGE + 3);
    expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
    expect(reads().lists).toHaveBeenCalledTimes(1);
  });

  it.each([
    ["an id no list has", `${LISTS}/700000000399999`],
    ["a custom list on the built-in path", `${LISTS}/${CUSTOM}`],
    ["a built-in list on the custom path", `${LISTS}/custom/${SMART}`],
  ])("%s shows list not found, not an error", async (_n, url) => {
    await openRoute(url);
    expect(await screen.findByText("List not found.")).toBeInTheDocument();
    expect(screen.queryByText(/Couldn't load/)).toBeNull();
    expect(screen.queryByText("Marcus D.")).toBeNull();
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
    expect(reads().listUsers).not.toHaveBeenCalled();
  });

  it("an unknown id is looked up through every /lists page before it reads as not found", async () => {
    listsImpl = async (p) => ({ list: synthLists(p?.offset ? 1 : LISTS_PAGE, p?.offset ?? 0), hasMore: !p?.offset });
    await openRoute(`${LISTS}/custom/700000000399999`);
    expect(await screen.findByText("List not found.")).toBeInTheDocument();
    expect(reads().lists.mock.calls).toEqual([[{ limit: LISTS_PAGE, offset: 0 }], [{ limit: LISTS_PAGE, offset: LISTS_PAGE }]]);
    expect(reads().listUsers).not.toHaveBeenCalled();
  });

  it("a list past the lookup cap says it can't be shown, not that it is missing", async () => {
    listsImpl = async (p) => ({ list: synthLists(LISTS_PAGE, p?.offset ?? 0), hasMore: true });
    await openRoute(`${LISTS}/custom/700000000399999`);
    expect(await screen.findByText("This list isn't in the first 500 lists, so it can't be shown.")).toBeInTheDocument();
    expect(screen.queryByText("List not found.")).toBeNull();
    expect(reads().lists.mock.calls).toEqual(Array.from({ length: LISTS_FIND_PAGES }, (_, i) => [{ limit: LISTS_PAGE, offset: i * LISTS_PAGE }]));
    expect(reads().listUsers).not.toHaveBeenCalled();
  });

  it("a 404 from /lists/{id}/users reads as not found", async () => {
    usersImpl = () => Promise.reject(new RelayError(404, { detail: "not found" }, "not found"));
    await openRoute(`${LISTS}/${SMART}`);
    expect(await screen.findByText("List not found.")).toBeInTheDocument();
    expect(screen.queryByText(/Couldn't load/)).toBeNull();
  });

  it("/lists/smart/{uuid}, the builder and its preview are greyed for dynamic lists and read nothing", async () => {
    for (const url of [`${LISTS}/smart/0f0e0d0c-0b0a-4908-8706-050403020100`, `${LISTS}/smart/new`, `${LISTS}/smart/new/preview`]) {
      await openRoute(url);
      expect(screen.getByTestId("fanvue-greyed")).toHaveAttribute("data-oi-reason", DYNAMIC);
      cleanup();
    }
    expect(spied).toBeNull();
  });
});

describe("List members: every read state", () => {
  const openWith = (o: FixtureOverrides, url = `${LISTS}/${SMART}`) => {
    overrides = o;
    return openRoute(url);
  };

  it("a skeleton while the list loads", async () => {
    await openWith({ lists: "loading" });
    await waitFor(() => expect(reads().lists).toHaveBeenCalled());
    expect(region("List members").querySelector("[data-loading]")).toBeInTheDocument();
  });

  it("a skeleton under the header while members load", async () => {
    await openWith({ listUsers: "loading" });
    expect(await screen.findByRole("heading", { name: "Subscribers" })).toBeInTheDocument();
    expect(region("List members").querySelector("[data-loading]")).toBeInTheDocument();
  });

  it("an empty list says so", async () => {
    await openWith({ listUsers: "empty" });
    expect(await screen.findByText("No one is in this list yet.")).toBeInTheDocument();
  });

  it("no lists at all reads as not found", async () => {
    await openWith({ lists: "empty" });
    expect(await screen.findByText("List not found.")).toBeInTheDocument();
    expect(reads().listUsers).not.toHaveBeenCalled();
  });

  it("the list lookup fails, and Retry reads /lists again with the same args", async () => {
    await openWith({ lists: "error" });
    expect(await screen.findByText("Couldn't load this list.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(reads().lists).toHaveBeenCalledTimes(2));
    const [a, b] = reads().lists.mock.calls;
    expect(b).toEqual(a);
    noRefresh(reads().lists);
  });

  it("the members read fails, and Retry reads them again with the same args", async () => {
    await openWith({ listUsers: "error" });
    expect(await screen.findByText("Couldn't load this list's members.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(reads().listUsers).toHaveBeenCalledTimes(2));
    const [a, b] = reads().listUsers.mock.calls;
    expect(b).toEqual(a);
    noRefresh(reads().listUsers);
  });

  it("a read the Official API lacks greys the members with its reason", async () => {
    await openWith({ lists: { lacks: "lists_gap" }, listUsers: { lacks: "lists_gap" } });
    expect((await screen.findAllByText("Fanvue's official API doesn't offer this", { selector: '[data-oi-reason="platform_lacks:lists_gap"] > p' }))[0]).toBeInTheDocument();
    describedAs(region("List members"), "platform_lacks:lists_gap");
  });

  it("members the Official API lacks grey the members with their reason under the header", async () => {
    await openWith({ listUsers: { lacks: "members_gap" } }, `${LISTS}/custom/${CUSTOM}`);
    expect((await screen.findAllByText("Fanvue's official API doesn't offer this", { selector: '[data-oi-reason="platform_lacks:members_gap"] > p' }))[0]).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "VIP whales" })).toBeInTheDocument();
    describedAs(region("List members"), "platform_lacks:members_gap");
  });

  it("a gone connection shows the relink panel", async () => {
    await openWith({ lists: "relink", listUsers: "relink" });
    expect(await screen.findByText("This creator's Fanvue connection needs to be linked again.")).toBeInTheDocument();
    expect(screen.queryByText("Retry")).not.toBeInTheDocument();
  });
});

describe("List writes", () => {
  const CTX = { accountId: "fv-a" };
  const MARCUS = 700000000000001;
  const spies: { mockRestore(): void }[] = [];
  const spy = <K extends "post" | "patch" | "delete">(k: K) => {
    const m = vi.spyOn(relay, k);
    spies.push(m);
    return m;
  };
  afterEach(() => {
    for (const m of spies.splice(0)) m.mockRestore();
  });
  const dialog = (name: string) => screen.getByRole("dialog", { name });

  it("Create list opens a modal, POSTs the trimmed name and reads the lists again", async () => {
    const post = spy("post").mockResolvedValue({ id: 1 });
    await openRoute(LISTS);
    await screen.findByText("Subscribers");
    await userEvent.click(screen.getByRole("button", { name: "Create list" }));
    const d = dialog("Create list");
    expect(within(d).getByRole("button", { name: "Create" })).toBeDisabled();
    await userEvent.type(within(d).getByRole("textbox", { name: "List name" }), "  New fans ");
    await userEvent.click(within(d).getByRole("button", { name: "Create" }));
    expect(post.mock.calls).toEqual([["/api/of/v2/lists", { name: "New fans" }, CTX]]);
    expect(await screen.findByRole("status")).toHaveTextContent('Created "New fans"');
    expect(screen.queryByRole("dialog")).toBeNull();
    await waitFor(() => expect(reads().lists).toHaveBeenCalledTimes(2));
  });

  it("Rename opens prefilled and PATCHes the new name", async () => {
    const patch = spy("patch").mockResolvedValue({});
    await openRoute(LISTS);
    await screen.findByText("Subscribers");
    await userEvent.click(screen.getByRole("button", { name: "Rename VIP whales" }));
    const d = dialog("Rename list");
    const input = within(d).getByRole("textbox", { name: "List name" });
    expect(input).toHaveValue("VIP whales");
    expect(within(d).getByRole("button", { name: "Rename" })).toBeDisabled();
    await userEvent.clear(input);
    await userEvent.type(input, "Whales{Enter}");
    expect(patch.mock.calls).toEqual([[`/api/of/v2/lists/${CUSTOM}`, { name: "Whales" }, CTX]]);
    expect(await screen.findByRole("status")).toHaveTextContent('Renamed to "Whales"');
    await waitFor(() => expect(reads().lists).toHaveBeenCalledTimes(2));
  });

  it("Delete asks first; cancel sends nothing, confirm DELETEs the list", async () => {
    const del = spy("delete").mockResolvedValue({});
    const confirm = vi.fn(() => false);
    vi.stubGlobal("confirm", confirm);
    await openRoute(LISTS);
    await screen.findByText("Subscribers");
    await userEvent.click(screen.getByRole("button", { name: "Delete VIP whales" }));
    expect(confirm).toHaveBeenCalledWith('Delete the list "VIP whales"? This can\'t be undone.');
    expect(del).not.toHaveBeenCalled();
    confirm.mockReturnValue(true);
    await userEvent.click(screen.getByRole("button", { name: "Delete VIP whales" }));
    await waitFor(() => expect(del.mock.calls).toEqual([[`/api/of/v2/lists/${CUSTOM}`, CTX]]));
    expect(await screen.findByRole("status")).toHaveTextContent('Deleted "VIP whales"');
    await waitFor(() => expect(reads().lists).toHaveBeenCalledTimes(2));
  });

  it("a refused delete shows plain text, not the code", async () => {
    spy("delete").mockRejectedValue(new RelayError(501, { detail: "platform_lacks:smart_list_write" }, "platform_lacks:smart_list_write"));
    vi.stubGlobal("confirm", () => true);
    await openRoute(LISTS);
    await screen.findByText("Subscribers");
    await userEvent.click(screen.getByRole("button", { name: "Delete VIP whales" }));
    expect(await screen.findByRole("status")).toHaveTextContent("Fanvue doesn't support this");
    expect(screen.getByRole("status")).not.toHaveTextContent(/platform_lacks/);
    expect(reads().lists).toHaveBeenCalledTimes(1);
  });

  it("a refused create keeps the modal open with the reason in plain words", async () => {
    spy("post").mockRejectedValue(new RelayError(501, { detail: "not_built:list_create" }, "not_built:list_create"));
    await openRoute(LISTS);
    await screen.findByText("Subscribers");
    await userEvent.click(screen.getByRole("button", { name: "Create list" }));
    await userEvent.type(within(dialog("Create list")).getByRole("textbox", { name: "List name" }), "X{Enter}");
    expect(await within(dialog("Create list")).findByRole("alert")).toHaveTextContent("Not available on Fanvue yet");
  });

  it("Remove DELETEs that member and reads the members again", async () => {
    const del = spy("delete").mockResolvedValue({});
    await openRoute(`${LISTS}/custom/${CUSTOM}`);
    await screen.findByText("Marcus D.");
    await userEvent.click(screen.getByRole("button", { name: "Remove Marcus D." }));
    expect(del.mock.calls).toEqual([[`/api/of/v2/lists/${CUSTOM}/users/${MARCUS}`, CTX]]);
    expect(await screen.findByRole("status")).toHaveTextContent("Removed Marcus D.");
    await waitFor(() => expect(reads().listUsers).toHaveBeenCalledTimes(2));
  });

  it("Add members lists fans from the first chats page, bulk POSTs the picks and says how many were confirmed", async () => {
    const post = spy("post").mockResolvedValue({ [CUSTOM]: [700000000000007] });
    await openRoute(`${LISTS}/custom/${CUSTOM}`);
    await screen.findByText("Marcus D.");
    await userEvent.click(screen.getByRole("button", { name: "Add members" }));
    const d = dialog("Add members");
    await within(d).findByText("Andre P.");
    expect(reads().chats.mock.calls).toEqual([[{ limit: 50 }]]);
    const marcus = within(d).getByRole("checkbox", { name: /^Marcus D\./ });
    expect(marcus).toBeDisabled();
    expect(marcus).toBeChecked();
    expect(within(d).getByRole("button", { name: "Add" })).toBeDisabled();
    for (const n of ["Andre P.", "Felix S.", "Noah G."]) await userEvent.click(within(d).getByRole("checkbox", { name: n }));
    await userEvent.click(within(d).getByRole("button", { name: "Add 3" }));
    expect(post.mock.calls).toEqual([["/api/of/v2/lists/users", { [CUSTOM]: [700000000000007, 700000000000008, 700000000000009] }, CTX]]);
    expect(await screen.findByRole("status")).toHaveTextContent("Added 1 of 3; 2 not confirmed");
    expect(screen.queryByRole("dialog")).toBeNull();
    await waitFor(() => expect(reads().listUsers).toHaveBeenCalledTimes(2));
  });

  it("a refused add keeps the picks and shows the reason in the modal", async () => {
    spy("post").mockRejectedValue(new RelayError(501, { detail: "platform_lacks:smart_list_write" }, "platform_lacks:smart_list_write"));
    await openRoute(`${LISTS}/custom/${CUSTOM}`);
    await screen.findByText("Marcus D.");
    await userEvent.click(screen.getByRole("button", { name: "Add members" }));
    const d = dialog("Add members");
    await userEvent.click(await within(d).findByRole("checkbox", { name: "Andre P." }));
    await userEvent.click(within(d).getByRole("button", { name: "Add 1" }));
    expect(await within(d).findByRole("alert")).toHaveTextContent("Fanvue doesn't support this");
    expect(within(d).getByRole("checkbox", { name: "Andre P." })).toBeChecked();
  });
});
