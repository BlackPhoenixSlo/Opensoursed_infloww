import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { act, cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createElement } from "react";

import type { MessageListProps } from "@/components/chat/MessageList";
import { FANVUE_CONTROLS, fanvueControl, controlReason, controlText } from "@/lib/fanvueControls";
import { FanvueReadsProvider, type FanvueReads, type MessagesResp, type ReadName } from "@/lib/fanvueReads";
import { fixtureFanvueReads, type FixtureOverrides } from "@/lib/fanvueFixtures";
import { aiFixtureFetch } from "@/lib/fanvueAiFixtures";
import chats from "@/lib/fanvue/fixtures/chats.json";
import { RelayError } from "@/lib/relay";
import { GENERIC_REFUSAL } from "@/lib/refusalText";
import type { AccountMeta } from "@/lib/relayTypes";
import { renderWithProviders } from "@/test-utils";

import { PAGE_SIZE, THREAD_EMPTY, UNKNOWN_CHAT } from "./FanvueMessages";
import { writeError } from "./listWritesForm";

vi.mock("@/lib/plugins.generated.register", () => ({ PLUGINS: [] }));

const nav = vi.hoisted(() => {
  const go = (write: "replaceState" | "pushState") => (url: string) => {
    window.history[write](null, "", url);
    window.dispatchEvent(new PopStateEvent("popstate"));
  };
  return { replace: vi.fn(go("replaceState")), push: vi.fn(go("pushState")), back: vi.fn(), go };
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
  };
});

vi.mock("@/components/shell/useFlags", () => ({ useFlags: () => ({ fansly_manager: true, fanvue_manager: true, leak_tracker: false, privacy_manager: false }) }));

const A: AccountMeta = { id: "fv-a", nickname: "Creator A", platform: "fanvue", has_session: true, is_active: true, proxy_down: false };
vi.mock("@/hooks/useAccounts", () => ({
  useAccounts: () => ({ isSuccess: true, data: { accounts: [A] } }),
  useActiveAccounts: () => [A],
}));
const grants = vi.hoisted(() => ({ pages: null as Set<string> | null }));
vi.mock("@/components/shell/useGrantedPages", () => ({ useGrantedPages: () => grants.pages }));
vi.mock("@/contexts/EmployeeContext", () => ({ useEmployee: () => ({ current: null }) }));
vi.mock("@/components/ui/AccountAvatarPicture", () => ({ AccountAvatarPicture: () => null }));

const marks = vi.hoisted(() => ({ fn: vi.fn() }));
vi.mock("./chatRead", async (orig) => ({ ...(await orig<typeof import("./chatRead")>()), markFanvueChat: marks.fn }));

const listProps = vi.hoisted(() => ({ last: null as MessageListProps | null }));
vi.mock("@/components/chat/MessageList", async (orig) => {
  const real = await orig<typeof import("@/components/chat/MessageList")>();
  return {
    ...real,
    MessageList: (p: MessageListProps) => {
      listProps.last = p;
      return createElement(real.MessageList, p);
    },
  };
});

import Layout from "@/app/fanvue-manager/layout";
import Page from "@/app/fanvue-manager/[section]/[[...path]]/page";

let overrides: FixtureOverrides = {};
let tweaks: Partial<FanvueReads> = {};
let spied: Record<ReadName, Mock> | null = null;
const factory = (): FanvueReads => {
  if (!spied) {
    const base: FanvueReads = { ...fixtureFanvueReads(overrides), ...tweaks };
    spied = Object.fromEntries(Object.entries(base).map(([k, f]) => [k, vi.fn(f)])) as unknown as Record<ReadName, Mock>;
  }
  return spied as unknown as FanvueReads;
};
const reads = () => spied!;

let desktop = true;
let fetchSpy: Mock;
let ai: ReturnType<typeof aiFixtureFetch>;
let sends: { url: string; account: string | null; body: { text: string } }[] = [];
let sendRefused: { status: number; body: unknown } | null = null;
const SEND_URL = `/api/of/v2/chats/${"700000000000001"}/messages`;
async function withSend(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
  const url = String(input);
  if (init?.method?.toUpperCase() !== "POST" || !url.endsWith(SEND_URL)) return ai.fetch(input, init);
  const body = JSON.parse(String(init.body));
  sends.push({ url, account: new Headers(init.headers).get("X-Account-Id"), body });
  if (sendRefused) return new Response(JSON.stringify(sendRefused.body), { status: sendRefused.status, headers: { "content-type": "application/json" } });
  return new Response(JSON.stringify({ id: 1794799999999999, text: body.text, fromUser: { id: 1 }, createdAt: "2026-11-15T11:00:00.000Z" }),
    { status: 200, headers: { "content-type": "application/json" } });
}
beforeEach(() => {
  overrides = {};
  grants.pages = null;
  sends = [];
  sendRefused = null;
  tweaks = {};
  spied = null;
  listProps.last = null;
  marks.fn.mockReset().mockResolvedValue(undefined);
  desktop = true;
  nav.push.mockClear();
  vi.stubGlobal("IntersectionObserver", class { observe() {} unobserve() {} disconnect() {} });
  vi.stubGlobal("matchMedia", (q: string) => ({
    matches: desktop, media: q, addEventListener: () => {}, removeEventListener: () => {},
  }));
  ai = aiFixtureFetch();
  fetchSpy = vi.fn(withSend);
  vi.stubGlobal("fetch", fetchSpy);
});
afterEach(() => {
  expect(ai.outside).toEqual([]);
  cleanup();
  vi.unstubAllGlobals();
});

async function openRoute(url = "/fanvue-manager/messages") {
  window.history.replaceState(null, "", url);
  const page = await Page({ params: Promise.resolve({ section: "messages", path: [] }), searchParams: Promise.resolve({}) });
  return renderWithProviders(<FanvueReadsProvider factory={factory}><Layout>{page}</Layout></FanvueReadsProvider>);
}

const root = () => screen.getByTestId("fanvue-manager");
const inbox = () => screen.getByRole("region", { name: "Chats" });
const thread = () => screen.getByRole("region", { name: "Chat" });
const rowNames = () => within(inbox()).getAllByRole("listitem").map((li) => li.querySelector(".font-medium")?.textContent);
const bubbleTexts = () => [...thread().querySelectorAll("[data-msg-id]")].map((b) => b.textContent);
const FAN1 = "700000000000001";
const FAN2 = "700000000000002";
const ownThread = (fanId: string, username = `fan${fanId.slice(-2)}`): MessagesResp => ({
  hasMore: false,
  list: [{ id: 1794700000000000 + Number(fanId.slice(-3)), text: `Thread of ${fanId}`, fromUser: { id: Number(fanId), username }, createdAt: "2026-11-15T10:00:00.000Z" }],
});
const FAN_ROW = /^[A-Z][a-z]+ [A-Z]\./;
const fan = (n: number) => new RegExp(`^${chats.list[n - 1].withUser.name.replace(".", "\\.")}`);

const WRITE_PROPS = ["onRetry", "onDiscard", "onCancelScheduled", "onToggleLike", "onQuoteReply", "onTogglePin", "onUnsend", "onSaveAsScript"] as const;

describe("inbox", () => {
  it("lists chats newest first with avatar through /img, name, preview, time and unread chip", async () => {
    await openRoute();
    expect(await within(inbox()).findByText("Marcus D.")).toBeInTheDocument();
    expect(rowNames().slice(0, 3)).toEqual(["Marcus D.", "Owen K.", "Theo R."]);
    const row = within(inbox()).getByRole("button", { name: fan(4) });
    expect(within(row).getByText("did you get my tip? wanted to say thanks for the custom")).toBeInTheDocument();
    expect(within(row).getByLabelText("4 unread")).toHaveTextContent("4");
    expect(within(row).queryByLabelText("Online")).toBeNull();
    expect(within(within(inbox()).getByRole("button", { name: fan(1) })).getByLabelText("Online")).toBeInTheDocument();
    expect(row.querySelector("time")?.textContent).toMatch(/\d/);
    expect(row.querySelector("img")?.getAttribute("src")).toMatch(/^\/img\?/);
    expect(within(inbox()).getByRole("button", { name: fan(5) }).querySelector("[aria-label$='unread']")).toBeNull();
    expect(reads().chats).toHaveBeenCalledWith({ limit: PAGE_SIZE, order: "recent", offset: 0 });
    expect(screen.getByText("Pick a chat to read it.")).toBeInTheDocument();
  });

  it("unread re-reads with the filter and toggles back; Online is greyed and reads nothing; Tipped and Priority are hidden", async () => {
    await openRoute();
    await within(inbox()).findByText("Marcus D.");
    const unread = within(inbox()).getByRole("button", { name: "Unread" });
    await userEvent.click(unread);
    await waitFor(() => expect(reads().chats).toHaveBeenLastCalledWith({ limit: PAGE_SIZE, order: "recent", filter: "unread", offset: 0 }));
    expect(unread).toHaveAttribute("aria-pressed", "true");
    await userEvent.click(unread);
    expect(unread).toHaveAttribute("aria-pressed", "false");
    const calls = reads().chats.mock.calls.length;
    const online = within(inbox()).getByRole("button", { name: "Online" });
    expect(online).toHaveAttribute("aria-disabled", "true");
    expect(online).toHaveAttribute("title", controlText(fanvueControl("/messages#filter-online")));
    await userEvent.click(online);
    expect(reads().chats).toHaveBeenCalledTimes(calls);
    for (const name of ["Tipped", "Priority"]) expect(within(inbox()).queryByRole("button", { name }), name).toBeNull();
  });

  it("search reads with query once typing settles and combines with Unread", async () => {
    await openRoute();
    await within(inbox()).findByText("Marcus D.");
    const box = within(inbox()).getByRole("textbox", { name: "Search fans" });
    expect(box).toHaveAttribute("data-oi-control", "/messages#search");
    expect(box).not.toHaveAttribute("aria-disabled");
    await userEvent.type(box, "mar");
    await waitFor(() => expect(reads().chats).toHaveBeenLastCalledWith({ limit: PAGE_SIZE, order: "recent", query: "mar", offset: 0 }));
    expect(reads().chats.mock.calls.map((c) => c[0]?.query).filter(Boolean)).toEqual(["mar"]);
    await userEvent.click(within(inbox()).getByRole("button", { name: "Unread" }));
    await waitFor(() => expect(reads().chats).toHaveBeenLastCalledWith({ limit: PAGE_SIZE, order: "recent", filter: "unread", query: "mar", offset: 0 }));
    await userEvent.clear(box);
    await waitFor(() => expect(reads().chats).toHaveBeenLastCalledWith({ limit: PAGE_SIZE, order: "recent", filter: "unread", offset: 0 }));
  });

  it("folder chips read with list_id after Unread, one active filter at a time", async () => {
    await openRoute();
    await within(inbox()).findByText("Marcus D.");
    const vip = await within(inbox()).findByRole("button", { name: "VIP whales" });
    expect(reads().folders).toHaveBeenCalledWith({ limit: 50 });
    const chips = within(inbox()).getAllByRole("button").map((b) => b.textContent);
    expect(chips.indexOf("VIP whales")).toBe(chips.indexOf("Unread") + 1);
    expect(vip).toHaveAttribute("data-oi-control", "/messages#filter-list");
    const unread = within(inbox()).getByRole("button", { name: "Unread" });
    await userEvent.click(unread);
    await userEvent.click(vip);
    await waitFor(() => expect(reads().chats).toHaveBeenLastCalledWith({ limit: PAGE_SIZE, order: "recent", list_id: "700000000300001", offset: 0 }));
    expect(vip).toHaveAttribute("aria-pressed", "true");
    expect(unread).toHaveAttribute("aria-pressed", "false");
    await userEvent.click(unread);
    await waitFor(() => expect(reads().chats).toHaveBeenLastCalledWith({ limit: PAGE_SIZE, order: "recent", filter: "unread", offset: 0 }));
    expect(vip).toHaveAttribute("aria-pressed", "false");
  });

  it("a list that is gone clears its chip and reads the folders again", async () => {
    tweaks = {
      chats: async (p) => (p?.list_id
        ? Promise.reject(new RelayError(501, { ok: false, detail: `list ${p.list_id} is not a Fanvue custom list` }, "gone"))
        : { hasMore: false, list: [{ withUser: { id: Number(FAN1), name: "Marcus D." } }] }),
    };
    await openRoute();
    await within(inbox()).findByText("Marcus D.");
    const vip = await within(inbox()).findByRole("button", { name: "VIP whales" });
    expect(reads().folders).toHaveBeenCalledTimes(1);
    await userEvent.click(vip);
    await waitFor(() => expect(reads().folders).toHaveBeenCalledTimes(2));
    expect(within(inbox()).getByRole("button", { name: "VIP whales" })).toHaveAttribute("aria-pressed", "false");
    expect(reads().chats).toHaveBeenCalledWith({ limit: PAGE_SIZE, order: "recent", list_id: "700000000300001", offset: 0 });
    expect(await within(inbox()).findByText("Marcus D.")).toBeInTheDocument();
  });

  it("a lost cursor shows the Relay message and Reload from the top reads offset 0 again", async () => {
    const page = (n: number) => ({
      hasMore: true,
      list: [{ withUser: { id: 700000000000100 + n, name: `Paged Fan ${n}` }, lastMessage: { id: 1, text: `p${n}`, createdAt: "2026-11-15T10:00:00.000Z" } }],
    });
    const lost = new RelayError(409, { detail: { error: "cursor_lost", message: "Reload the chat list from the top" } }, "Reload the chat list from the top");
    tweaks = { chats: async (p) => ((p?.offset ?? 0) > 0 ? Promise.reject(lost) : page(0)) };
    await openRoute();
    await within(inbox()).findByText("Paged Fan 0");
    await userEvent.click(within(inbox()).getByRole("button", { name: "Load more chats" }));
    const status = await within(inbox()).findByRole("status");
    expect(status).toHaveTextContent("Reload the chat list from the top");
    expect(within(inbox()).queryByRole("button", { name: /Load more/ })).not.toBeInTheDocument();
    const reload = within(status).getByRole("button", { name: "Reload from the top" });
    expect(reload).toHaveAttribute("data-oi-control", "/messages#inbox");
    const before = reads().chats.mock.calls.length;
    await userEvent.click(reload);
    await waitFor(() => expect(reads().chats.mock.calls.length).toBe(before + 1));
    expect(reads().chats).toHaveBeenLastCalledWith({ limit: PAGE_SIZE, order: "recent", offset: 0 });
    expect(await within(inbox()).findByRole("button", { name: "Load more chats" })).toBeInTheDocument();
    expect(within(inbox()).queryByRole("status")).not.toBeInTheDocument();
  });

  it("advances past an empty split inbox page using the scanned count", async () => {
    tweaks = { chats: async (p) => p?.offset
      ? { hasMore: false, list: [{ withUser: { id: Number(FAN1), name: "Second page fan" } }] }
      : { hasMore: true, scanned: PAGE_SIZE, list: [] } };
    await openRoute();
    await userEvent.click(await within(inbox()).findByRole("button", { name: "Load more chats" }));
    expect(await within(inbox()).findByText("Second page fan")).toBeInTheDocument();
    expect(reads().chats).toHaveBeenLastCalledWith({ limit: PAGE_SIZE, order: "recent", offset: PAGE_SIZE });
  });

  it("pages with Load more chats while the read says there are more", async () => {
    const page = (n: number, more: boolean) => ({
      hasMore: more,
      list: [{ withUser: { id: 700000000000100 + n, name: `Paged Fan ${n}` }, lastMessage: { id: 1, text: `p${n}`, createdAt: "2026-11-15T10:00:00.000Z" } }],
    });
    tweaks = { chats: async (p) => page(p?.offset ?? 0, (p?.offset ?? 0) === 0) };
    await openRoute();
    await within(inbox()).findByText("Paged Fan 0");
    await userEvent.click(within(inbox()).getByRole("button", { name: "Load more chats" }));
    expect(await within(inbox()).findByText("Paged Fan 1")).toBeInTheDocument();
    expect(reads().chats).toHaveBeenLastCalledWith({ limit: PAGE_SIZE, order: "recent", offset: 1 });
    expect(within(inbox()).queryByRole("button", { name: "Load more chats" })).not.toBeInTheDocument();
  });

  it("a skeleton while chats load", async () => {
    overrides = { chats: "loading" };
    await openRoute();
    await waitFor(() => expect(inbox().querySelector("[data-loading]")).toBeInTheDocument());
  });

  it("empty shows its line", async () => {
    overrides = { chats: "empty" };
    await openRoute();
    expect(await within(inbox()).findByText("No chats yet.")).toBeInTheDocument();
  });

  it("a failed read shows the error and Retry reads again without a forced refresh or reload", async () => {
    overrides = { chats: "error" };
    await openRoute();
    expect(await within(inbox()).findByText("Couldn't load chats.")).toBeInTheDocument();
    const retry = within(inbox()).getByRole("button", { name: "Retry" });
    expect(retry).toHaveAttribute("data-oi-control", "shell#retry");
    await userEvent.click(retry);
    await waitFor(() => expect(reads().chats).toHaveBeenCalledTimes(2));
    for (const call of reads().chats.mock.calls) expect(call).toEqual([{ limit: PAGE_SIZE, order: "recent", offset: 0 }]);
  });

  it("a read the Official API lacks shows its reason and greys the filters", async () => {
    overrides = { chats: { lacks: "chat_list" } };
    await openRoute();
    const lacks = await within(inbox()).findByText("Fanvue's official API doesn't offer this", { selector: '[data-oi-reason="platform_lacks:chat_list"] > p' });
    expect(lacks.closest("[aria-disabled='true']")).toHaveAttribute("data-oi-reason", "platform_lacks:chat_list");
    const unread = within(inbox()).getByRole("button", { name: "Unread" });
    expect(unread).toHaveAttribute("aria-disabled", "true");
    expect(unread).toHaveAttribute("data-oi-reason", "platform_lacks:chat_list");
    await userEvent.click(unread);
    expect(reads().chats).toHaveBeenCalledTimes(1);
  });

  it("a gone connection replaces the body with the relink panel", async () => {
    overrides = { chats: "relink" };
    await openRoute();
    expect(await screen.findByText("This creator's Fanvue connection needs to be linked again.")).toBeInTheDocument();
    expect(screen.queryByText("Retry")).not.toBeInTheDocument();
  });
});

describe("thread", () => {
  it("clicking a chat pins its creator in the URL and loads the thread oldest first", async () => {
    await openRoute("/fanvue-manager/messages");
    await userEvent.click(await within(inbox()).findByRole("button", { name: fan(1) }));
    expect(nav.push).toHaveBeenCalledWith(`/fanvue-manager/messages?creator=fv-a&chat=${FAN1}`, { scroll: false });
    await within(thread()).findByText("good morning! just saw your new post, you look amazing");
    expect(bubbleTexts()[0]).toContain("good morning! just saw your new post, you look amazing");
    expect(bubbleTexts().at(-1)).toContain("you're the sweetest, thank you babe");
    expect(within(thread()).getByRole("heading", { name: "Marcus D." })).toBeInTheDocument();
    expect(within(inbox()).getByRole("button", { name: fan(1) })).toHaveAttribute("aria-current", "true");
    const p = listProps.last!;
    for (const k of WRITE_PROPS) expect(p[k], k).toBeUndefined();
    expect(p.ownerUserId).toBe("f1c7a5e0-0000-4000-8000-000000000001");
    expect(within(thread()).getByText("Start of conversation.")).toBeInTheDocument();
  });

  it("every messages read peeks and no read can mark read or send", async () => {
    await openRoute(`/fanvue-manager/messages?chat=${FAN1}`);
    await within(thread()).findByText("good morning! just saw your new post, you look amazing");
    expect(reads().messages).toHaveBeenCalledWith(FAN1, { limit: PAGE_SIZE, order: "desc", peek: 1 });
    for (const call of reads().messages.mock.calls) expect(call[1]).toMatchObject({ peek: 1 });
    expect(within(thread()).getByRole("heading", { name: "Marcus D." })).toBeInTheDocument();
    expect(within(thread()).getByRole("img", { name: "Online" })).toBeInTheDocument();
    expect(reads().chat).not.toHaveBeenCalled();
    expect(Object.keys(reads()).filter((k) => /mark|read(?!s)|send|post|block|seen/i.test(k))).toEqual([]);
  });

  it("opening a chat marks it read once; Mark unread and Mark read write their way", async () => {
    await openRoute(`/fanvue-manager/messages?chat=${FAN1}`);
    await within(thread()).findByText("good morning! just saw your new post, you look amazing");
    const sent = () => marks.fn.mock.calls.map((c) => c.slice(1));
    expect(sent()).toEqual([["fv-a", FAN1, true]]);
    await userEvent.click(within(thread()).getByRole("button", { name: "Mark unread" }));
    expect(sent()).toEqual([["fv-a", FAN1, true], ["fv-a", FAN1, false]]);
    await userEvent.click(within(thread()).getByRole("button", { name: "Mark read" }));
    expect(sent()).toEqual([["fv-a", FAN1, true], ["fv-a", FAN1, false], ["fv-a", FAN1, true]]);
  });

  it("a refused Mark unread says why", async () => {
    await openRoute(`/fanvue-manager/messages?chat=${FAN1}`);
    await within(thread()).findByText("good morning! just saw your new post, you look amazing");
    const refused = new RelayError(502, null);
    marks.fn.mockRejectedValueOnce(refused);
    await userEvent.click(within(thread()).getByRole("button", { name: "Mark unread" }));
    expect(await within(thread()).findByText(writeError(refused))).toHaveAttribute("role", "status");
  });

  it("a read-only role opens a chat without marking it read; Mark read and Mark unread are greyed with a plain reason", async () => {
    grants.pages = new Set(["/fanvue-manager/messages"]);
    await openRoute(`/fanvue-manager/messages?chat=${FAN1}`);
    await within(thread()).findByText("good morning! just saw your new post, you look amazing");
    for (const name of ["Mark read", "Mark unread"]) {
      const b = within(thread()).getByRole("button", { name });
      expect(b).toHaveAttribute("aria-disabled", "true");
      expect(b).toHaveAttribute("title", "Your role can't mark chats read or unread.");
      expect(b).toHaveAttribute("data-oi-reason", "role_denied");
      await userEvent.click(b);
    }
    expect(marks.fn).not.toHaveBeenCalled();
  });

  it("history Back and Forward swap the open thread between chat A and chat B", async () => {
    tweaks = { messages: async (fanId) => ownThread(String(fanId)) };
    await openRoute(`/fanvue-manager/messages?chat=${FAN1}`);
    await within(thread()).findByText(`Thread of ${FAN1}`);
    await userEvent.click(within(inbox()).getByRole("button", { name: fan(2) }));
    expect(await within(thread()).findByText(`Thread of ${FAN2}`)).toBeInTheDocument();
    expect(within(thread()).getByRole("heading", { name: "Owen K." })).toBeInTheDocument();
    act(() => window.history.back());
    expect(await within(thread()).findByText(`Thread of ${FAN1}`)).toBeInTheDocument();
    expect(window.location.search).toBe(`?chat=${FAN1}`);
    expect(within(thread()).getByRole("heading", { name: "Marcus D." })).toBeInTheDocument();
    expect(within(thread()).queryByText(`Thread of ${FAN2}`)).not.toBeInTheDocument();
    act(() => window.history.forward());
    expect(await within(thread()).findByText(`Thread of ${FAN2}`)).toBeInTheDocument();
    expect(window.location.search).toBe(`?chat=${FAN2}&creator=fv-a`);
    expect(within(thread()).getByRole("heading", { name: "Owen K." })).toBeInTheDocument();
  });

  it("an alias the first read refuses as not found shows the not-in-inbox line, no Retry and no chat actions", async () => {
    const GONE = "799999999999999";
    const notFound = () => Promise.reject(new RelayError(404, { detail: "not found" }, "not found"));
    tweaks = { messages: notFound, chat: notFound };
    await openRoute(`/fanvue-manager/messages?chat=${GONE}`);
    expect(await within(thread()).findByText(UNKNOWN_CHAT)).toBeInTheDocument();
    expect(within(thread()).queryByText(THREAD_EMPTY)).not.toBeInTheDocument();
    expect(within(thread()).getByRole("heading", { name: "Chat" })).toBeInTheDocument();
    expect(within(thread()).queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();
    expect(within(thread()).queryByRole("toolbar", { name: "Chat actions" })).not.toBeInTheDocument();
    expect(reads().messages).toHaveBeenCalledWith(GONE, { limit: PAGE_SIZE, order: "desc", peek: 1 });
  });

  it.each([true, false])("a chat id that isn't an alias (a raw Fanvue uuid) shows the not-in-inbox line with no composer, reads, AI or mark-as-read (desktop %s)", async (wide) => {
    desktop = wide;
    const RAW = "00000000-0000-4000-8000-000f00000001";
    await openRoute(`/fanvue-manager/messages?chat=${RAW}`);
    expect(await within(thread()).findByText(UNKNOWN_CHAT)).toBeInTheDocument();
    expect(within(thread()).getByRole("heading", { name: "Chat" })).toBeInTheDocument();
    for (const role of ["toolbar", "textbox"] as const) expect(within(thread()).queryByRole(role)).not.toBeInTheDocument();
    for (const name of ["Send", "Fan AI", "Retry"]) expect(within(thread()).queryByRole("button", { name })).not.toBeInTheDocument();
    await act(() => new Promise((r) => setTimeout(r, 50)));
    expect(reads().messages).not.toHaveBeenCalled();
    expect(reads().chat).not.toHaveBeenCalled();
    expect(marks.fn).not.toHaveBeenCalled();
    expect(ai.calls).toEqual([]);
    expect(fetchSpy.mock.calls.map(([u]) => String(u)).filter((u) => u.includes(RAW))).toEqual([]);
  });

  it("reloads the thread head when the older cursor is lost", async () => {
    const base = fixtureFanvueReads();
    tweaks = {
      messages: async (fanId, p) => (p?.before_id
        ? Promise.reject(new RelayError(409, { detail: { error: "cursor_lost" } }))
        : { ...(await base.messages(fanId)), hasMore: true }),
    };
    await openRoute(`/fanvue-manager/messages?chat=${FAN1}`);
    await userEvent.click(await within(thread()).findByRole("button", { name: "↑ Load older messages" }));
    await userEvent.click(await within(thread()).findByRole("button", { name: "Reload from the top" }));
    await waitFor(() => expect(reads().messages).toHaveBeenCalledTimes(3));
    expect(reads().messages.mock.calls[2][1]?.before_id).toBeUndefined();
  });

  it("a 404 on an older page keeps the loaded bubbles and offers the paging Retry", async () => {
    const base = fixtureFanvueReads();
    tweaks = {
      messages: async (fanId, p) => (p?.before_id
        ? Promise.reject(new RelayError(404, { detail: "not found" }, "not found"))
        : { ...(await base.messages(fanId)), hasMore: true }),
    };
    await openRoute(`/fanvue-manager/messages?chat=${FAN1}`);
    await within(thread()).findByText("good morning! just saw your new post, you look amazing");
    await userEvent.click(within(thread()).getByRole("button", { name: "↑ Load older messages" }));
    const retry = await within(thread()).findByRole("button", { name: "Couldn’t load older messages · Retry" });
    expect(retry).toHaveAttribute("data-oi-control", "/messages?chat={chatUuid}#thread");
    expect(within(thread()).getByText("good morning! just saw your new post, you look amazing")).toBeInTheDocument();
    expect(within(thread()).queryByText(UNKNOWN_CHAT)).not.toBeInTheDocument();
    expect(within(thread()).getByRole("toolbar", { name: "Chat actions" })).toBeInTheDocument();
    await userEvent.click(retry);
    await waitFor(() => expect(reads().messages).toHaveBeenCalledTimes(3));
    expect(reads().messages.mock.calls[2][1]).toMatchObject({ peek: 1, before_id: 1794732900158777 });
  });

  it("a chat past the loaded inbox pages reads that one chat for its name and online dot, without paging the inbox", async () => {
    const FAR = "700000000000999";
    tweaks = {
      messages: async (fanId) => ownThread(String(fanId), "fixturefar"),
      chat: async (fanId) => ({ withUser: { id: Number(fanId), name: "Far Fan", username: "fixturefar", isOnline: true } }),
    };
    await openRoute(`/fanvue-manager/messages?chat=${FAR}`);
    expect(await within(thread()).findByText(`Thread of ${FAR}`)).toBeInTheDocument();
    expect(await within(thread()).findByRole("heading", { name: "Far Fan" })).toBeInTheDocument();
    expect(within(thread()).getByRole("img", { name: "Online" })).toBeInTheDocument();
    expect(reads().chat).toHaveBeenCalledTimes(1);
    expect(reads().chat).toHaveBeenCalledWith(FAR);
    expect(reads().chats).toHaveBeenCalledTimes(1);
    expect(reads().chats).toHaveBeenCalledWith({ limit: PAGE_SIZE, order: "recent", offset: 0 });
  });

  it("a chat whose one-chat read fails still opens, named from the fan's messages", async () => {
    const FAR = "700000000000999";
    tweaks = {
      messages: async (fanId) => ownThread(String(fanId), "fixturefar"),
      chat: async () => Promise.reject(new RelayError(404, { detail: "not found" }, "not found")),
    };
    await openRoute(`/fanvue-manager/messages?chat=${FAR}`);
    expect(await within(thread()).findByText(`Thread of ${FAR}`)).toBeInTheDocument();
    await waitFor(() => expect(reads().chat).toHaveBeenCalledTimes(1));
    expect(within(thread()).getByRole("heading", { name: "fixturefar" })).toBeInTheDocument();
    expect(within(thread()).queryByRole("img", { name: "Online" })).not.toBeInTheDocument();
  });

  it("a fan's photo reaches the thread with its media", async () => {
    const photo = { id: 100000000000011, type: "photo", files: { full: { url: "https://media.example.test/fake/1.jpg" } } };
    tweaks = { messages: async (fanId) => {
      const t = ownThread(String(fanId));
      return { ...t, list: [{ ...t.list[0], text: "", media: [photo], mediaCount: 1 }] } as MessagesResp;
    } };
    await openRoute(`/fanvue-manager/messages?chat=${FAN1}`);
    await waitFor(() => expect(listProps.last?.messages[0]?.media).toEqual([photo]));
  });

  it("a chat picked from a filtered list opens with that row's name though the unfiltered list lacks it", async () => {
    const ONLY = "700000000000555";
    tweaks = {
      chats: async (p) => ({
        hasMore: false,
        list: p?.filter === "unread"
          ? [{ withUser: { id: Number(ONLY), name: "Filtered Fan", username: "filteredfan" }, unreadMessagesCount: 1 }]
          : [{ withUser: { id: Number(FAN1), name: "Marcus D." } }],
      }),
      messages: async (fanId) => ownThread(String(fanId), "filteredfan"),
    };
    await openRoute();
    await within(inbox()).findByText("Marcus D.");
    await userEvent.click(within(inbox()).getByRole("button", { name: "Unread" }));
    await userEvent.click(await within(inbox()).findByRole("button", { name: /Filtered Fan/ }));
    expect(await within(thread()).findByText(`Thread of ${ONLY}`)).toBeInTheDocument();
    expect(within(thread()).getByRole("heading", { name: "Filtered Fan" })).toBeInTheDocument();
  });

  it("load older while the read says there are more, with before_id, then the start", async () => {
    const older: MessagesResp = { hasMore: false, list: [{ id: 1794700000000777, text: "Fixture older message", fromUser: { id: 700000000000001 }, createdAt: "2026-11-14T08:00:00.000Z" }] };
    const base = fixtureFanvueReads();
    tweaks = {
      messages: async (fanId, p) => (p?.before_id ? older : { ...(await base.messages(fanId)), hasMore: true }),
    };
    await openRoute(`/fanvue-manager/messages?chat=${FAN1}`);
    await within(thread()).findByText("good morning! just saw your new post, you look amazing");
    await userEvent.click(within(thread()).getByRole("button", { name: "↑ Load older messages" }));
    expect(await within(thread()).findByText("Fixture older message")).toBeInTheDocument();
    expect(reads().messages).toHaveBeenLastCalledWith(FAN1, { limit: PAGE_SIZE, order: "desc", peek: 1, before_id: 1794732900158777 });
    expect(bubbleTexts()[0]).toContain("Fixture older message");
    expect(within(thread()).getByText("Start of conversation.")).toBeInTheDocument();
  });

  it.each([
    ["loading", "loading" as const],
    ["empty", "empty" as const],
    ["error", "error" as const],
    ["lacks", { lacks: "chat_history" }],
  ])("thread read state: %s", async (kind, state) => {
    overrides = { messages: state };
    await openRoute(`/fanvue-manager/messages?chat=${FAN1}`);
    await within(thread()).findByRole("heading", { name: "Marcus D." });
    if (kind === "loading") expect(within(thread()).getByRole("status", { name: "Loading messages" })).toBeInTheDocument();
    if (kind === "empty") {
      expect(await within(thread()).findByText(THREAD_EMPTY)).toBeInTheDocument();
      expect(within(thread()).queryByText(UNKNOWN_CHAT)).not.toBeInTheDocument();
    }
    if (kind === "lacks") expect(await within(thread()).findByText("Fanvue's official API doesn't offer this", { selector: '[data-oi-reason="platform_lacks:chat_history"] > p' })).toBeInTheDocument();
    if (kind === "error") {
      expect(await within(thread()).findByText("Couldn't load this chat.")).toBeInTheDocument();
      await userEvent.click(within(thread()).getByRole("button", { name: "Retry" }));
      await waitFor(() => expect(reads().messages).toHaveBeenCalledTimes(2));
      expect(reads().messages.mock.calls[1]).toEqual([FAN1, { limit: PAGE_SIZE, order: "desc", peek: 1 }]);
    }
  });

  it("a gone connection on the thread read shows the relink panel", async () => {
    overrides = { messages: "relink" };
    await openRoute(`/fanvue-manager/messages?chat=${FAN1}`);
    expect(await screen.findByText("This creator's Fanvue connection needs to be linked again.")).toBeInTheDocument();
  });
});

describe("phone", () => {
  beforeEach(() => {
    desktop = false;
  });

  it("no ?chat= shows only the list", async () => {
    await openRoute();
    await within(inbox()).findByText("Marcus D.");
    expect(screen.queryByRole("region", { name: "Chat" })).not.toBeInTheDocument();
  });

  it("?chat= shows only the thread, and Back clears chat and keeps ?creator=", async () => {
    await openRoute(`/fanvue-manager/messages?creator=fv-a&chat=${FAN1}`);
    await within(thread()).findByText("good morning! just saw your new post, you look amazing");
    expect(screen.queryByRole("region", { name: "Chats" })).not.toBeInTheDocument();
    const back = within(thread()).getByRole("button", { name: "Back" });
    expect(back).toHaveAttribute("data-oi-control", "/messages?chat={chatUuid}#thread");
    await userEvent.click(back);
    expect(nav.push).toHaveBeenLastCalledWith("/fanvue-manager/messages?creator=fv-a", { scroll: false });
    expect(await within(inbox()).findByText("Marcus D.")).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Chat" })).not.toBeInTheDocument();
  });
});

describe("controls", () => {
  const phoneOnly = new Set(["/messages?chat={chatUuid}#fan-ai-toggle"]);
  const pageRows = FANVUE_CONTROLS
    .filter((r) => (r.page === "/messages" || r.page === "/messages?chat={chatUuid}") && !phoneOnly.has(r.id)).map((r) => r.id);

  it("every Phase 01 row for this page renders with its status; greyed show their reason", async () => {
    await openRoute(`/fanvue-manager/messages?chat=${FAN1}`);
    await within(thread()).findByText("good morning! just saw your new post, you look amazing");
    await within(inbox()).findByRole("button", { name: "VIP whales" });
    for (const id of pageRows) {
      const st = fanvueControl(id);
      const el = root().querySelector(`[data-oi-control="${id}"]`);
      if (st.status === "hidden") {
        expect(el, id).toBeNull();
        continue;
      }
      expect(el, id).not.toBeNull();
      const reason = controlReason(st);
      if (reason === null) expect(el, id).not.toHaveAttribute("aria-disabled");
      else {
        expect(el, id).toHaveAttribute("aria-disabled", "true");
        expect(el, id).toHaveAttribute("data-oi-reason", reason);
        expect(el, id).toHaveAttribute("title", controlText(st));
        expect(el, id).not.toHaveAttribute("disabled");
      }
    }
    expect(fanvueControl("/messages#search")).toMatchObject({ status: "wired" });
    expect(fanvueControl("/messages#filter-online")).toMatchObject({ status: "greyed", kind: "lacks" });
    expect(fanvueControl("/messages?chat={chatUuid}#send")).toMatchObject({ status: "wired" });
  });

  it("every interactive element on the page carries its own data-oi-control", async () => {
    const base = fixtureFanvueReads();
    tweaks = { messages: async (fanId) => ({ ...(await base.messages(fanId)), hasMore: true }) };
    await openRoute(`/fanvue-manager/messages?chat=${FAN1}`);
    await within(thread()).findByText("good morning! just saw your new post, you look amazing");
    const interactive = "button, a, input, select, textarea, summary, [role=button], [role=combobox], [role=radio], [tabindex]";
    const controls = [inbox(), thread()].flatMap((r) => [...r.querySelectorAll(interactive)]);
    expect(controls.length).toBeGreaterThan(30);
    for (const el of controls) expect(el, el.outerHTML.slice(0, 120)).toHaveAttribute("data-oi-control");
    expect(within(thread()).getByRole("button", { name: "↑ Load older messages" })).toHaveAttribute("data-oi-control", "/messages?chat={chatUuid}#thread");
    const translate = await within(thread()).findAllByRole("button", { name: "Translate" });
    expect(translate.length).toBeGreaterThan(0);
    for (const b of translate) expect(b).toHaveAttribute("data-oi-control", "/messages?chat={chatUuid}#translate");
    for (const b of within(inbox()).getAllByRole("button", { name: FAN_ROW })) expect(b).toHaveAttribute("data-oi-control", "/messages#inbox");
    expect(within(thread()).queryByRole("button", { name: "More message actions" })).not.toBeInTheDocument();
    expect(within(thread()).queryByRole("button", { name: "Details" })).not.toBeInTheDocument();
  });

  it("clicking or typing in every greyed control reads nothing, sends nothing and keeps the URL", async () => {
    await openRoute(`/fanvue-manager/messages?chat=${FAN1}`);
    await within(thread()).findByText("good morning! just saw your new post, you look amazing");
    const before = Object.fromEntries(Object.entries(reads()).map(([k, m]) => [k, m.mock.calls.length]));
    const url = window.location.href;
    const greyed = [...root().querySelectorAll<HTMLElement>("[data-oi-control][aria-disabled='true']")];
    expect(greyed.length).toBeGreaterThan(15);
    for (const el of greyed) {
      await userEvent.click(el);
      if (el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement) {
        await userEvent.type(el, "hi{enter}");
        expect(el.value).toBe("");
      }
    }
    expect(Object.fromEntries(Object.entries(reads()).map(([k, m]) => [k, m.mock.calls.length]))).toEqual(before);
    expect(window.location.href).toBe(url);
    expect(nav.push).not.toHaveBeenCalled();
  });
});

describe("send", () => {
  const box = () => within(thread()).getByRole("textbox", { name: "Message" }) as HTMLTextAreaElement;
  const sendButton = () => within(thread()).getByRole("button", { name: "Send" });
  const opened = async () => {
    await openRoute(`/fanvue-manager/messages?chat=${FAN1}`);
    await within(thread()).findByText("good morning! just saw your new post, you look amazing");
  };

  it("a writer's Send posts the draft once to the chat send route the main app uses, then clears it", async () => {
    grants.pages = new Set(["/fanvue-manager/messages", "/of-manager/messages"]);
    await opened();
    expect(sendButton()).not.toHaveAttribute("aria-disabled");
    await userEvent.type(box(), "hey you");
    await userEvent.click(sendButton());
    await waitFor(() => expect(within(thread()).getAllByRole("status").some((s) => s.textContent?.includes("Sent"))).toBe(true));
    expect(sends).toEqual([{ url: expect.stringMatching(/\/api\/of\/v2\/chats\/700000000000001\/messages$/), account: "fv-a", body: expect.objectContaining({ text: "hey you" }) }]);
    expect(box().value).toBe("");
  });

  it.each([
    ["422 pydantic", 422, { detail: [{ type: "int_parsing", loc: ["path", "chat_id"], msg: "Input should be a valid integer, unable to parse string as an integer" }] }, GENERIC_REFUSAL],
    ["404 unknown_alias", 404, { detail: { upstream_status: 404, upstream_body: "unknown_alias" } }, UNKNOWN_CHAT],
  ])("a %s send refusal shows plain wording, never the status or the validator text", async (_n, status, body, shown) => {
    grants.pages = new Set(["/fanvue-manager/messages", "/of-manager/messages"]);
    sendRefused = { status, body };
    await opened();
    await userEvent.type(box(), "hey you");
    await userEvent.click(sendButton());
    const alert = await within(thread()).findByRole("alert");
    expect(alert).toHaveTextContent(shown);
    expect(alert.textContent).not.toMatch(/HTTP|Input should be|unknown_alias/);
  });

  it("an empty draft sends nothing", async () => {
    await opened();
    await userEvent.click(sendButton());
    expect(sends).toEqual([]);
  });

  it("a read-only role sees Send and the message box greyed with a plain reason and sends nothing", async () => {
    grants.pages = new Set(["/fanvue-manager/messages"]);
    await opened();
    for (const el of [sendButton(), box()]) {
      expect(el).toHaveAttribute("aria-disabled", "true");
      expect(el).toHaveAttribute("title", "Your role can't send messages.");
      expect(el).toHaveAttribute("data-oi-reason", "role_denied");
    }
    await userEvent.type(box(), "hi");
    await userEvent.click(sendButton());
    expect(box().value).toBe("");
    expect(sends).toEqual([]);
    expect(within(thread()).getAllByRole("status")[0]).toHaveTextContent("Your role can't send messages.");
  });
});
