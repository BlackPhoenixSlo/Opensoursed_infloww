import { Suspense } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import { jsonRes, renderWithProviders } from "@/test-utils";
import { FanslyManagerPage } from "@/components/fansly-manager/FanslyManagerPage";
import { setBlurMode } from "@/hooks/useBlurMode";
import { findNavLink } from "@/lib/nav";
import type { FeatureFlags } from "@/lib/appliedSettings";
import { NO_FLAGS } from "@/lib/featureFlags";

let flags: FeatureFlags | undefined;
vi.mock("@/components/shell/useFlags", () => ({
  useFlags: () => flags,
  useFlag: (f?: keyof FeatureFlags) => (f ? flags?.[f] : true),
}));
let granted: Set<string> | null = null;
vi.mock("@/components/shell/useGrantedPages", async (orig) => ({
  ...(await orig<typeof import("@/components/shell/useGrantedPages")>()),
  useGrantedPages: () => granted,
}));
vi.mock("@/hooks/useAccounts", () => ({
  useAccounts: () => ({ isSuccess: true, data: { accounts: ACCOUNTS } }),
  useActiveAccounts: () => ACCOUNTS,
}));
const ACCOUNTS = [{ id: "fy-1", nickname: "Fixture Fansly", platform: "fansly", has_session: true }];

const deepLinks: unknown[] = [];
vi.mock("@/components/chat/ChatSurface", () => ({}));
vi.mock("@/components/chat/LazyChatSurface", () => ({ primeChatSurface: () => {} }));
vi.mock("@/components/chat/LazyFanList", () => ({ preloadFanList: () => {} }));
vi.mock("@/contexts/ModelGroupContext", () => ({ ModelGroupProvider: ({ children }: { children: React.ReactNode }) => children }));
vi.mock("@/components/chat/MessagesPro", () => ({
  MessagesPro: ({ deepLink }: { deepLink: unknown }) => { deepLinks.push(deepLink); return <p>Messages Pro chat</p>; },
}));

const FAN_A = "900733873764769793";
const FAN_B = "900733873764769801";
const chat = (group: string, fan: string, name: string, text: string | null, unread: number, mediaCount = 0) => ({
  id: group,
  withUser: { id: fan, name, username: name.toLowerCase().replace(/ /g, ""), avatar: `https://cdn.test/${fan}.jpg` },
  lastMessage: text === null && !mediaCount ? null : { id: 1, text: text ?? "", createdAt: "2026-12-19T10:00:00Z", mediaCount },
  unreadMessagesCount: unread,
  hasUnreadMessages: unread > 0,
  isMutedNotifications: false,
});
let chats: (url: string) => Response;

let fetchMock: ReturnType<typeof vi.fn>;
beforeEach(() => {
  flags = { ...NO_FLAGS, fansly_manager: true };
  granted = null;
  deepLinks.length = 0;
  chats = () => jsonRes({
    list: [chat("g1", FAN_A, "Fixture Fan", "<p>Fixture hello</p>", 12), chat("g2", FAN_B, "Fixture Quiet", null, 0, 2)],
    hasMore: false,
  });
  fetchMock = vi.fn(async (url: string) => {
    if (url.startsWith("/api/of/v2/chats?")) return chats(url);
    return jsonRes({ detail: "unmocked" }, 404);
  });
  vi.stubGlobal("fetch", fetchMock);
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  setBlurMode("off");
});

const header = (call: unknown[], name: string) => new Headers((call[1] as RequestInit | undefined)?.headers).get(name);
const row = (name: string) => screen.getByText(name).closest("li")!;

async function open() {
  renderWithProviders(<FanslyManagerPage link={findNavLink("/fansly-manager/messages")!} />);
  await screen.findByText("Fixture Fan");
}

describe("Fansly Messages", () => {
  it("lists the creator's live chats with fan, last message, time and unread, reading only the chat list", async () => {
    await open();
    expect(within(row("Fixture Fan")).getByText("Fixture hello")).toBeInTheDocument();
    expect(within(row("Fixture Fan")).getByText("9+")).toBeInTheDocument();
    expect(within(row("Fixture Fan")).getByRole("time")).toHaveAttribute("dateTime", "2026-12-19T10:00:00Z");
    expect(within(row("Fixture Quiet")).getByText("Media")).toBeInTheDocument();
    expect(within(row("Fixture Quiet")).queryByText(/^\d|9\+/)).not.toBeInTheDocument();
    const reads = fetchMock.mock.calls.filter(([u]) => String(u).split("?")[0] !== "/api/of/v2/users/me");
    expect(reads.map(([u]) => String(u))).toEqual(["/api/of/v2/chats?limit=50&offset=0"]);
    expect(header(reads[0], "X-Account-Id")).toBe("fy-1");
  });

  it("each row links to that fan's chat in Messages Pro, and the chat page opens it for that creator", async () => {
    await open();
    const link = within(row("Fixture Fan")).getByRole("link");
    expect(link).toHaveAttribute("href", `/messages-pro/fy-1/${FAN_A}`);
    expect(within(row("Fixture Quiet")).getByRole("link")).toHaveAttribute("href", `/messages-pro/fy-1/${FAN_B}`);
    const [, , accountId, fanId] = link.getAttribute("href")!.split("/");
    const { default: DeepLinkPage } = await import("@/app/messages-pro/[accountId]/[fanId]/page");
    cleanup();
    await act(async () => {
      render(<Suspense><DeepLinkPage params={Promise.resolve({ accountId, fanId })} /></Suspense>);
    });
    expect(await screen.findByText("Messages Pro chat")).toBeInTheDocument();
    expect(deepLinks.at(-1)).toEqual({ accountId: "fy-1", fanId: FAN_A });
  });

  it("without the Messages Pro page grant the rows show but do not link", async () => {
    granted = new Set(["/fansly-manager/messages"]);
    await open();
    expect(screen.getByText("Fixture Quiet")).toBeInTheDocument();
    expect(screen.queryAllByRole("link")).toEqual([]);
  });

  it("blurs the fan avatars in SFW mode", async () => {
    act(() => setBlurMode("constant"));
    await open();
    const imgs = screen.getByRole("list", { name: "Chats" }).querySelectorAll("img");
    expect(imgs.length).toBe(2);
    for (const img of imgs) expect(img).toHaveClass("blur-md");
  });

  it("shows the empty state, and a retry on a failed read", async () => {
    chats = () => jsonRes({ list: [], hasMore: false });
    renderWithProviders(<FanslyManagerPage link={findNavLink("/fansly-manager/messages")!} />);
    expect(await screen.findByText("No chats yet")).toBeInTheDocument();
    cleanup();
    chats = () => jsonRes({ detail: "boom" }, 500);
    renderWithProviders(<FanslyManagerPage link={findNavLink("/fansly-manager/messages")!} />);
    expect(await screen.findByText("Could not load chats.")).toBeInTheDocument();
    chats = () => jsonRes({ list: [chat("g1", FAN_A, "Fixture Fan", "hi", 0)], hasMore: false });
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("Fixture Fan")).toBeInTheDocument();
  });

  it("Load more reads the next page by offset", async () => {
    chats = (url) => {
      const off = Number(new URLSearchParams(url.split("?")[1]).get("offset"));
      return off === 0
        ? jsonRes({ list: [chat("g1", FAN_A, "Fixture Fan", "hi", 0)], hasMore: true })
        : jsonRes({ list: [chat("g2", FAN_B, "Fixture Quiet", "yo", 0)], hasMore: false });
    };
    await open();
    fireEvent.click(screen.getByRole("button", { name: "Load more" }));
    expect(await screen.findByText("Fixture Quiet")).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole("button", { name: "Load more" })).not.toBeInTheDocument());
    expect(fetchMock.mock.calls.map(([u]) => String(u)).filter((u) => u.startsWith("/api/of/v2/chats"))).toEqual([
      "/api/of/v2/chats?limit=50&offset=0",
      "/api/of/v2/chats?limit=50&offset=50",
    ]);
  });
});
