import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

const { scope, accounts } = vi.hoisted(() => ({
  scope: { accountId: null as string | null },
  accounts: [] as { id: string; nickname: string; platform?: string }[],
}));

vi.mock("@/lib/relay", async (orig) =>
  (await import("./composerTestHarness")).mockRelayModule(await orig()));
vi.mock("./VaultPicker", async () =>
  (await import("./composerTestHarness")).vaultPickerStubModule);
vi.mock("@/hooks/useAccounts", async (orig) => ({
  ...(await orig<typeof import("@/hooks/useAccounts")>()),
  useActiveAccounts: () => accounts,
  useAccounts: () => ({ isLoading: false }),
}));
vi.mock("@/contexts/ScopeContext", async (orig) => ({
  ...(await orig<typeof import("@/contexts/ScopeContext")>()),
  useScope: () => scope,
}));
vi.mock("@/components/shell/useGrantedPages", async (orig) => ({
  ...(await orig<typeof import("@/components/shell/useGrantedPages")>()),
  useActionAllowed: () => true,
}));
vi.mock("./FanDrawer", () => ({ FanDrawer: () => null }));
vi.mock("@/contexts/UserContext", async (orig) => ({
  ...(await orig<typeof import("@/contexts/UserContext")>()),
  useUser: () => ({ user: null, loading: false, logout: vi.fn() }),
}));
vi.mock("@/contexts/ChatterContext", async (orig) => {
  const value = { chatter: null, loading: false, logout: vi.fn() };
  return { ...(await orig<typeof import("@/contexts/ChatterContext")>()), useChatter: () => value, useOptionalChatter: () => value };
});
vi.mock("@/contexts/EmployeeContext", async (orig) => {
  const value = { current: null, hydrated: true, pickedId: null, clear: vi.fn() };
  return { ...(await orig<typeof import("@/contexts/EmployeeContext")>()), useEmployee: () => value };
});
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), back: vi.fn() }),
  usePathname: () => "/notifications",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

import NotificationsPage from "@/components/NotificationsPage";
import { chatterAccountsQuery } from "@/lib/chatterAccounts";
import { PLATFORMS, resetPlatformForTests, setPlatform, type AccountPlatform, type Platform } from "@/lib/platform";
import type { OFChatItem, OFMessage } from "@/lib/relay";
import { makeTestQueryClient, renderWithProviders } from "@/test-utils";
import { ChatSurface } from "./ChatSurface";
import { observerStub, renderComposer, resetComposerHarness, routeRelay } from "./composerTestHarness";
import { useUnsendChoice } from "./UnsendChoice";

const ROWS = PLATFORMS.map((p) => [p.key, p.label] as [Platform, string]);
const SHORT = ROWS.map(([p, label]) => [p, p === "onlyfans" ? "OF" : label] as [Platform, string]);
const SHORT_OR_UNKNOWN: [AccountPlatform, string][] = [...SHORT, ["unknown", "the platform"]];
const DIRECT = { id: 11700529168223, text: "fixture direct", isFromQueue: false } as unknown as OFMessage;
const MASS = { id: 11706310608197, text: "fixture mass", isFromQueue: true, canUnsendQueue: true } as unknown as OFMessage;

const unsendOne = vi.fn();
const confirm = vi.spyOn(window, "confirm");
const alert = vi.spyOn(window, "alert");

function clientFor(list: { id: string; platform?: string }[]) {
  const client = makeTestQueryClient();
  client.setQueryData(chatterAccountsQuery.queryKey, list.map((a) => ({ account_id: a.id, platform: a.platform })) as never);
  return client;
}

beforeEach(() => {
  resetComposerHarness();
  resetPlatformForTests();
  scope.accountId = null;
  accounts.length = 0;
  unsendOne.mockReset();
  confirm.mockReset().mockReturnValue(true);
  alert.mockReset().mockImplementation(() => {});
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function Unsend({ msg, platform }: { msg: OFMessage; platform: AccountPlatform }) {
  const { onUnsend, dialog } = useUnsendChoice({ unsendOne, unsendQueue: vi.fn() }, platform);
  return <><button type="button" onClick={() => onUnsend?.(msg)}>Unsend bubble</button>{dialog}</>;
}

async function unsendForAll(platform: AccountPlatform, reply: unknown) {
  const user = userEvent.setup();
  unsendOne.mockResolvedValue(reply);
  renderWithProviders(<Unsend msg={MASS} platform={platform} />);
  await user.click(screen.getByRole("button", { name: "Unsend bubble" }));
  await user.click(await screen.findByRole("radio", { name: "Unsend for all recipients" }));
  expect(screen.getByText(/^This message was part of a mass send/).textContent)
    .toBe(`This message was part of a mass send.${platform === "onlyfans" ? " OF allows unsending within ~24h." : ""}`);
  await user.click(screen.getByRole("button", { name: "Unsend" }));
  await waitFor(() => expect(alert).toHaveBeenCalledTimes(1));
  return String(alert.mock.calls[0][0]);
}

describe("unsend wording", () => {
  it.each(SHORT_OR_UNKNOWN)("%s: the confirm claims the 24 h window on OnlyFans only", async (platform) => {
    unsendOne.mockResolvedValue({});
    renderWithProviders(<Unsend msg={DIRECT} platform={platform} />);
    await userEvent.click(screen.getByRole("button", { name: "Unsend bubble" }));
    await waitFor(() => expect(confirm).toHaveBeenCalledTimes(1));
    expect(confirm.mock.calls[0][0]).toBe(platform === "onlyfans"
      ? "Unsend this message from this chat? OF allows this within ~24h."
      : "Unsend this message from this chat?");
  });

  it.each(SHORT_OR_UNKNOWN)("%s: the two mass-unsend alerts name the Creator's platform", async (platform, name) => {
    expect(await unsendForAll(platform, {}))
      .toBe(`Unsent from this conversation only: ${name} returned no mass send to unsend for all recipients.`);
    cleanup();
    alert.mockClear();
    expect(await unsendForAll(platform, { queue: { id: 7, canUnsend: false } }))
      .toBe(`Unsent from this conversation only: ${name} no longer lets this mass send be unsent for all recipients.`);
  });

  it.each(ROWS)("%s: in a chat whose Creator is still loading, the sidebar's platform decides the 24 h window", async (platform) => {
    setPlatform(platform);
    vi.stubGlobal("IntersectionObserver", observerStub);
    vi.stubGlobal("matchMedia", (query: string) => ({
      matches: false, media: query, addEventListener: vi.fn(), removeEventListener: vi.fn(),
    }));
    routeRelay("/api/of/v2/chats/500/messages?", () => ({
      list: [{ id: 9_000_105, text: "our line", fromUser: { id: 11 }, createdAt: new Date().toISOString(), media: [] }],
      hasMore: false,
    }));
    const chat = {
      withUser: { id: 500, name: "Fan", username: "fan", avatar: null },
      hasUnread: false, unreadMessagesCount: 0, canSendMessage: true, canNotSendReason: null,
    } as unknown as OFChatItem;
    confirm.mockReturnValue(false);
    renderWithProviders(<ChatSurface accountId="11" fanId={500} chat={chat} insightsOpenAtStart={false} />, clientFor([]));
    await userEvent.click(await screen.findByRole("button", { name: "More message actions" }));
    await userEvent.click(await screen.findByRole("menuitem", { name: "Unsend" }));
    await waitFor(() => expect(confirm).toHaveBeenCalledTimes(1));
    expect(confirm.mock.calls[0][0]).toBe(
      `Unsend this message from this chat?${platform === "onlyfans" ? " OF allows this within ~24h." : ""}`);
  });
});

describe("blocked chat note", () => {
  it.each(SHORT_OR_UNKNOWN)("%s: names the Creator's platform", async (platform, name) => {
    await renderComposer({ canSend: false }, clientFor([{ id: "acct-1", platform }]));
    expect(screen.getByText(/Sending disabled/).textContent)
      .toBe(`⚠ Sending disabled — ${name} blocked this chat.`);
  });

  it.each(SHORT)("%s: names the sidebar's platform while the Creator is still loading", async (platform, name) => {
    setPlatform(platform);
    await renderComposer({ canSend: false }, clientFor([]));
    expect(screen.getByText(/Sending disabled/).textContent).toBe(`⚠ Sending disabled — ${name} blocked this chat.`);
  });
});

describe("Notifications heading", () => {
  const heading = () => screen.getByRole("heading", { level: 2 }).textContent;
  const open = (list: typeof accounts) => {
    accounts.push(...list);
    renderWithProviders(<NotificationsPage />, clientFor(list));
  };

  it.each(ROWS)("%s: a scoped Creator's platform, whatever the sidebar shows", (platform, label) => {
    const other = platform === "onlyfans" ? "fansly" : "onlyfans";
    setPlatform(other);
    scope.accountId = "a";
    open([{ id: "a", nickname: "A", platform }, { id: "b", nickname: "B", platform: other }]);
    expect(heading()).toBe(`${label} notifications`);
  });

  it.each(ROWS)("%s: All Creators, every one of them there", (platform, label) => {
    open([{ id: "a", nickname: "A", platform }, { id: "b", nickname: "B", platform }]);
    expect(heading()).toBe(`${label} notifications`);
  });

  it("All Creators on two platforms names both", () => {
    open([{ id: "a", nickname: "A", platform: "onlyfans" }, { id: "b", nickname: "B", platform: "fansly" }]);
    expect(heading()).toBe("OnlyFans and Fansly notifications");
  });

  it("a Creator on an unregistered platform is not called OnlyFans", () => {
    open([{ id: "a", nickname: "A", platform: "newsite" }]);
    expect(heading()).toBe("Unknown platform notifications");
  });

  it.each(ROWS)("%s: with no Creator the sidebar's platform", (platform, label) => {
    setPlatform(platform);
    open([]);
    expect(heading()).toBe(`${label} notifications`);
  });
});
