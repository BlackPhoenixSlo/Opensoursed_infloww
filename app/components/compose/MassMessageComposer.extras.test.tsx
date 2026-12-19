import type { LiveCheckMethod } from "@/lib/platform";
import type { ReactElement } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";

import { makeTestQueryClient, renderWithProviders as render } from "@/test-utils";
import { MassMessageComposer } from "@/components/compose/MassMessageComposer";
import { THRESHOLDS_ONLINE_EXPIRED } from "@/components/compose/massSendGate";
import { EXTRA_LABEL } from "@/lib/openinflowwwwExtras";
import { ownerAccountsQuery } from "@/lib/ownerAccounts";
import { relay } from "@/lib/relay";
import { resetPlatformForTests } from "@/lib/platform";

type Fixture = {
  id: string; nickname: string; color: string; platform?: string; live_check?: LiveCheckMethod[]; has_session?: boolean;
};
const BASE: Fixture[] = [{ id: "acct1", nickname: "A", color: "#fff" }, { id: "acct2", nickname: "B", color: "#fff" }];
const fixtures = vi.hoisted(() => ({
  accounts: [] as Fixture[],
  scope: { scope: { kind: "all" } } as { scope: { kind: "all" } | { kind: "model"; accountId: string } },
}));
vi.mock("@/contexts/UserContext", async (importOriginal) => {
  const value = { user: { user_id: "mass-owner" } };
  return {
    ...await importOriginal<typeof import("@/contexts/UserContext")>(),
    useOptionalUser: () => value,
    useUser: () => value,
  };
});
vi.mock("@/contexts/ChatterContext", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/contexts/ChatterContext")>(),
  useChatter: () => ({ chatter: null }),
}));

const rosterKey = ownerAccountsQuery("mass-owner").queryKey;
const seedRoster = (client: ReturnType<typeof makeTestQueryClient>, accounts: Fixture[]) =>
  client.setQueryData(rosterKey, {
    accounts: accounts.map((a) => ({ is_active: true, has_session: true, ...a })),
    active_account_id: null,
  });

function renderWithRoster(ui: ReactElement, client = makeTestQueryClient()) {
  seedRoster(client, fixtures.accounts);
  return render(ui, client);
}

const postSpy = vi.fn(async (..._a: unknown[]) => ({}));
vi.mock("@/lib/relay", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/lib/relay")>();
  return { ...mod, relay: { ...mod.relay, post: (...a: unknown[]) => postSpy(...a), get: vi.fn(async () => []) } };
});
vi.mock("@/contexts/EmployeeContext", () => ({ useEmployee: () => ({ current: { id: 1 } }) }));
vi.mock("@/hooks/useEmployeeKey", () => ({ useEmployeeKey: () => "1", usePrincipalId: () => "mass-owner" }));
vi.mock("@/hooks/useIsDesktop", () => ({ useIsDesktop: () => true }));
vi.mock("@/contexts/ScopeContext", () => ({ useScope: () => fixtures.scope }));
vi.mock("@/hooks/useAllModelsInclude", () => ({
  useAllModelsInclude: () => ({ isIncluded: () => true, toggle: vi.fn() }),
}));
const { useSmartListsSpy } = vi.hoisted(() => ({ useSmartListsSpy: vi.fn() }));
vi.mock("@/hooks/useSmartLists", () => {
  const lists = { data: [{ id: 7, name: "Whales" }] };
  return {
    useSmartLists: (accountId: string | null) => {
      useSmartListsSpy(accountId);
      return accountId ? lists : { data: undefined };
    },
    resolveSmartLists: vi.fn(async (ids: ReadonlySet<number>) => (ids.size ? [101, 102] : [])),
  };
});
vi.mock("@/components/chat/VaultPicker", () => ({ VaultPicker: () => null }));
vi.mock("@/components/chat/GifPicker", () => ({
  GifPickerButton: ({ onToggle }: { onToggle: () => void }) => <button type="button" onClick={onToggle}>GIF</button>,
  GifPickerStrip: ({ onPick }: { onPick: (g: { id: string; thumbUrl: string; fullUrl: string; title: string }) => void }) => (
    <>
      {["one", "two"].map((t) => (
        <button key={t} type="button" onClick={() => onPick({ id: `g-${t}`, thumbUrl: "", fullUrl: "", title: t })}>
          pick {t}
        </button>
      ))}
    </>
  ),
}));

beforeEach(() => {
  fixtures.accounts = BASE;
  fixtures.scope = { scope: { kind: "all" } };
});
afterEach(() => {
  cleanup();
  postSpy.mockClear();
  vi.restoreAllMocks();
  window.localStorage.clear();
  resetPlatformForTests();
});

const broadcast = () => screen.getByRole("button", { name: /^Publish$/ });
const typeText = (v: string) => fireEvent.change(screen.getByPlaceholderText("Enter your message..."), { target: { value: v } });

describe("MassMessageComposer — Exclude rows + kept online extras", () => {
  const RECENT = /^Fans who were sent direct messages, automated messages or priority messages recently/;
  const col = (name: "Include" | "Exclude") => within(screen.getByRole("group", { name }));
  const num = (label: string, v: string) => fireEvent.change(screen.getByLabelText(label), { target: { value: v } });

  it("no Online targeting panel, even in Mass Online", () => {
    renderWithRoster(<MassMessageComposer preset={{ onlineOnly: true }} onClose={() => {}} />);
    expect(screen.queryByText("Online targeting")).toBeNull();
  });

  it("Exclude rows sit above the Exclude search and lists; all wired rows enabled", () => {
    renderWithRoster(<MassMessageComposer onClose={() => {}} />);
    const recent = col("Exclude").getByRole("checkbox", { name: RECENT });
    const search = col("Exclude").getByLabelText("Search Exclude");
    expect(recent.compareDocumentPosition(search) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(col("Exclude").getByRole("checkbox", { name: /^Fans who previously viewed attached media$/ })).toBeEnabled();
    expect(col("Exclude").getByRole("checkbox", { name: /^Fans with unread messages$/ })).toBeEnabled();
    expect(col("Exclude").getByRole("checkbox", { name: /^Creators$/ })).toBeEnabled();
    expect(col("Include").getByLabelText("Fans with unread messages (up to N)")).toBeInTheDocument();
    expect(col("Include").getByLabelText("Expired over N days")).toBeInTheDocument();
  });

  it("each row round-trips to its body key", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const onClose = vi.fn();
    renderWithRoster(<MassMessageComposer onClose={onClose} />);
    typeText("hello");
    num("Fans with unread messages (up to N)", "50");
    num("Chatted with in the last N hrs", "3");
    num("Cap chatted-with to N fans", "20");
    num("Expired over N days", "60");
    num("Fans who messaged me in the last N hrs", "4");
    fireEvent.click(col("Exclude").getByRole("checkbox", { name: RECENT }));
    num("Recently sent within N days", "1");
    num("Recently sent within N hours", "2");
    fireEvent.click(col("Exclude").getByRole("checkbox", { name: /^Fans who previously viewed attached media$/ }));
    fireEvent.click(col("Exclude").getByRole("checkbox", { name: /^Fans with unread messages$/ }));
    fireEvent.click(col("Exclude").getByRole("checkbox", { name: /^Creators$/ }));
    await waitFor(() => expect(broadcast()).toBeEnabled());
    fireEvent.click(broadcast());
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    const body = postSpy.mock.calls[0][1] as Record<string, unknown>;
    expect(body).toMatchObject({
      unread_limit: 50, recent_chat_hours: 3, recent_chat_limit: 20, expired_over_days: 60,
      exclude_inbound_hours: 4, exclude_replied_hours: 26, exclude_viewed_media: true, exclude_unread: true,
      exclude_creators: true,
    });
  });

  it.each([false, true])("kept extras carry the ExtraTag only when labelExtras=%s", (labelExtras) => {
    renderWithRoster(<MassMessageComposer onClose={() => {}} labelExtras={labelExtras} />);
    for (const label of [
      "Fans with unread messages (up to N)", "Chatted with in the last N hrs", "Expired over N days",
      "Fans who messaged me in the last N hrs",
    ]) {
      expect(screen.getByLabelText(label).closest(`[title="${EXTRA_LABEL}"]`) !== null).toBe(labelExtras);
    }
  });

  it("Expired over + Online fans keeps the server's refusal", async () => {
    renderWithRoster(<MassMessageComposer onClose={() => {}} />);
    typeText("hello");
    num("Expired over N days", "60");
    fireEvent.click(screen.getByRole("checkbox", { name: "Online fans" }));
    await waitFor(() => expect(broadcast().getAttribute("title")).toBe(THRESHOLDS_ONLINE_EXPIRED));
  });
});

describe("MassMessageComposer — Message card", () => {
  it("a Creator picked in Tag other Creator(s) rides as tagged_users", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const get = vi.mocked(relay.get);
    get.mockImplementation((async (path: string) => path.startsWith("/api/of/v2/posts/tagged-friend-users")
      ? { items: [{ id: 77, user: { id: 77, name: "Mia", username: "mia" } }], hasMore: false }
      : []) as typeof relay.get);
    try {
      const onClose = vi.fn();
      renderWithRoster(<MassMessageComposer onClose={onClose} />);
      typeText("hello");
      fireEvent.click(screen.getByRole("button", { name: "Tag creator" }));
      fireEvent.click(await screen.findByRole("button", { name: /Mia/ }));
      await waitFor(() => expect(broadcast()).toBeEnabled());
      fireEvent.click(broadcast());
      await waitFor(() => expect(onClose).toHaveBeenCalled());
      expect((postSpy.mock.calls[0][1] as Record<string, unknown>).tagged_users).toEqual([77]);
    } finally {
      get.mockImplementation((async () => []) as typeof relay.get);
    }
  });

  it("all-models hides price, media and Tag other Creator(s)", () => {
    renderWithRoster(<MassMessageComposer onClose={() => {}} />);
    fireEvent.click(screen.getByRole("checkbox", { name: /Broadcast from ALL models/ }));
    expect(screen.queryByLabelText("Message price:")).toBeNull();
    expect(screen.queryByRole("button", { name: "Select" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Tag creator" })).toBeNull();
    expect(screen.getByText("Collection1", { selector: "h4" })).toBeInTheDocument();
  });

  it("Funnel follow-up lives in its own card directly below Message", () => {
    renderWithRoster(<MassMessageComposer onClose={() => {}} />);
    const messageSection = screen.getByRole("button", { name: "Message" }).closest("section");
    const funnelSection = screen.getByRole("heading", { name: /Funnel follow-up/ }).closest("section");
    expect(messageSection).not.toBeNull();
    expect(funnelSection).not.toBeNull();
    expect(messageSection).not.toBe(funnelSection);
    expect(messageSection?.nextElementSibling).toBe(funnelSection);
  });
});

describe("MassMessageComposer — New message header", () => {
  const back = () => screen.getByRole("button", { name: "Back" });

  it("Back from an opener without nav just closes: no Create message pop-up", async () => {
    const ask = vi.spyOn(window, "confirm");
    const onClose = vi.fn();
    renderWithRoster(<MassMessageComposer preset={{ onlineOnly: true }} forcedAccountId="acct1" onClose={onClose} />);
    fireEvent.click(back());
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
    expect(ask).not.toHaveBeenCalled();
    expect(screen.queryByRole("dialog", { name: "Create message" })).toBeNull();
  });

  it("Back on a touched draft asks first: No keeps it, Yes closes", async () => {
    const ask = vi.spyOn(window, "confirm").mockReturnValue(false);
    const onClose = vi.fn();
    renderWithRoster(<MassMessageComposer onClose={onClose} />);
    typeText("hello");
    fireEvent.click(back());
    await waitFor(() => expect(ask).toHaveBeenCalledWith("Discard this draft?"));
    expect(onClose).not.toHaveBeenCalled();
    ask.mockReturnValue(true);
    fireEvent.click(back());
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
  });

  it("a double Publish click asks once and sends once", async () => {
    const ask = vi.spyOn(window, "confirm").mockReturnValue(true);
    const onClose = vi.fn();
    renderWithRoster(<MassMessageComposer onClose={onClose} />);
    typeText("hello");
    await waitFor(() => expect(broadcast()).toBeEnabled());
    fireEvent.click(broadcast());
    fireEvent.click(broadcast());
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(ask).toHaveBeenCalledTimes(1);
    expect(postSpy).toHaveBeenCalledTimes(1);
  });
});
