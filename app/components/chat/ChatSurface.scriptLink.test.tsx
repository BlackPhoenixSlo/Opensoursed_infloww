import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
vi.mock("@/hooks/useCan", async () => {
  const { can } = await import("@/lib/platform");
  const { capabilityPresentation } = await import("@/lib/capabilityPresentation");
  return {
    useCapability: (_: unknown, cap: Parameters<typeof can>[1]) => capabilityPresentation("onlyfans", cap),
    useCan: (_: unknown, cap: Parameters<typeof can>[1]) => can("onlyfans", cap),
    useCanOrFallback: (_: unknown, cap: Parameters<typeof can>[1]) => can("onlyfans", cap),
    useAccountPlatform: (id: string | null | undefined) => (id ? "onlyfans" : null),
  };
});
vi.mock("@/lib/plugins.generated.register", () => ({
  PLUGINS: [{
    scriptSource: {
      owns: (id: string | null | undefined) => /^SRC\d+$/.test(id ?? ""),
      searchPrefix: "src",
      label: "source script",
      useSource: () => ({
        scriptId: "SRC1",
        next: { scriptId: "SRC1", step: 1, label: "1", text: "source line one" },
        dismiss: () => {}, skip: () => {}, markSent: () => {},
      }),
      StepAction: ({ onDraft }: { onDraft: (t: string) => void }) => (
        <button type="button" data-testid="step-action" onClick={(e) => { e.stopPropagation(); onDraft(" drafted"); }}>Draft</button>
      ),
    },
  }],
}));
import { act, cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("@/lib/relay", async (orig) =>
  (await import("./composerTestHarness")).mockRelayModule(await orig()));
vi.mock("./VaultPicker", async () =>
  (await import("./composerTestHarness")).vaultPickerStubModule);
vi.mock("@/lib/events", async (orig) => ({
  ...(await orig<typeof import("@/lib/events")>()),
  eventBus: { isConnected: () => false, isPaused: () => false, onStateChange: () => () => {}, on: () => () => {} },
}));
vi.mock("@/components/shell/useGrantedPages", () => ({ useActionAllowed: () => true }));
vi.mock("./FanDrawer", () => ({ FanDrawer: () => null }));
vi.mock("@/contexts/UserContext", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/contexts/UserContext")>();
  const value = { user: { user_id: "u-owner", username: "owner" }, loading: false, logout: vi.fn() };
  return { ...actual, useUser: () => value, useOptionalUser: () => value };
});
vi.mock("@/contexts/ChatterContext", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/contexts/ChatterContext")>();
  const value = { chatter: null, loading: false, logout: vi.fn() };
  return { ...actual, useChatter: () => value, useOptionalChatter: () => value };
});
vi.mock("@/contexts/EmployeeContext", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/contexts/EmployeeContext")>();
  const value = { current: null, hydrated: true, pickedId: null, clear: vi.fn() };
  return { ...actual, useEmployee: () => value };
});

import { observerStub, relayPost, resetComposerHarness, routeRelay } from "./composerTestHarness";
import type { OFChatItem, SavedReply } from "@/lib/relay";
import { makeTestQueryClient, renderWithProviders } from "@/test-utils";
import { ChatSurface } from "./ChatSurface";

const ACCT = "100000002";
const FAN = 200000002;
const CHAT = {
  withUser: { id: FAN, name: "Fixture Fan Two", username: "fixturefantwo", avatar: null },
  hasUnread: false, unreadMessagesCount: 0, isOnline: false, canSendMessage: true, canNotSendReason: null,
} as unknown as OFChatItem;
const SEND = `/api/of/v2/chats/${FAN}/messages`;

const row = (id: number, text: string, over: Partial<SavedReply> = {}): SavedReply => ({
  id, account_id: ACCT, title: `Title ${id}`, text, price: 0, locked_text: false, media: [],
  script_id: null, script_step: null, ...over,
});
const LIST = [
  row(61, "Synthetic step two", { script_id: "synthetic-seq", script_step: 2 }),
  row(62, "Synthetic step one", { script_id: "synthetic-seq", script_step: 1 }),
];

const textbox = () => screen.getByPlaceholderText('Press "/" + keyword to quickly search scripts') as HTMLTextAreaElement;
const panel = () => screen.getByRole("dialog", { name: "Scripts" });
const sentBodies = () => relayPost.mock.calls.filter(([p]) => p === SEND).map(([, b]) => b as Record<string, unknown>);

beforeEach(() => {
  resetComposerHarness();
  vi.stubGlobal("IntersectionObserver", observerStub);
  vi.stubGlobal("matchMedia", (query: string) => ({
    matches: false, media: query, addEventListener: vi.fn(), removeEventListener: vi.fn(),
    addListener: vi.fn(), removeListener: vi.fn(), onchange: null, dispatchEvent: vi.fn(),
  }));
  routeRelay("/admin/saved-replies/sequences", () => ({ list: [] }));
  routeRelay("/admin/saved-replies", () => ({ list: LIST }));
  relayPost.mockImplementation((path: string) =>
    Promise.resolve(path === SEND ? { id: 778, text: "sent", createdAt: new Date().toISOString() } : {}));
});
afterEach(() => {
  cleanup();
  relayPost.mockReset();
  relayPost.mockImplementation(() => Promise.resolve({}));
  vi.unstubAllGlobals();
});

async function slashPickSequenceOption() {
  const user = userEvent.setup();
  renderWithProviders(<ChatSurface accountId={ACCT} fanId={FAN} chat={CHAT} insightsOpenAtStart={false} />);
  await user.type(textbox(), "/synthetic");
  await waitFor(() => expect(within(panel()).queryByRole("list", { name: "Script cards" })).not.toBeNull());
  await user.click(within(panel()).getByRole("tab", { name: "Sequence" }));
  await user.keyboard("{Enter}");
  await waitFor(() => expect(textbox().value).toBe("Synthetic step one"));
  return user;
}

describe("ChatSurface sends the Script link", () => {
  it("Slash search → Sequence Option → edit → send posts that Option's saved_reply_id", async () => {
    const user = await slashPickSequenceOption();
    await user.type(textbox(), " babe");
    await user.keyboard("{Enter}");
    await waitFor(() => expect(sentBodies()).toHaveLength(1));
    expect(sentBodies()[0]).toMatchObject({ text: "Synthetic step one babe", saved_reply_id: 62 });
  });

  it("a step action's draft that replaces the pick sends no saved_reply_id", async () => {
    const user = await slashPickSequenceOption();
    await user.click(await screen.findByTestId("step-action"));
    await waitFor(() => expect(textbox().value).toContain("drafted"));
    await user.click(textbox());
    await user.keyboard("{Enter}");
    await waitFor(() => expect(sentBodies()).toHaveLength(1));
    expect(sentBodies()[0]).not.toHaveProperty("saved_reply_id");
  });

  it("clearing the picked text and typing a new message sends no saved_reply_id", async () => {
    const user = await slashPickSequenceOption();
    await user.clear(textbox());
    await user.type(textbox(), "something else{Enter}");
    await waitFor(() => expect(sentBodies()).toHaveLength(1));
    expect(sentBodies()[0]).toMatchObject({ text: "something else" });
    expect(sentBodies()[0]).not.toHaveProperty("saved_reply_id");
  });
});

describe("ChatSurface header name", () => {
  it("follows the chat list row's newer name, like the row, not the click-time chat", async () => {
    const client = makeTestQueryClient();
    const stale = { ...CHAT, withUser: { ...CHAT.withUser, displayName: "Brayden" } } as OFChatItem;
    renderWithProviders(<ChatSurface accountId={ACCT} fanId={FAN} chat={stale} insightsOpenAtStart={false} />, client);
    expect((await screen.findAllByText("Brayden")).length).toBeGreaterThan(0);
    act(() => {
      client.setQueryData(["chats", ACCT], {
        pages: [{ rows: [{ ...stale, withUser: { ...stale.withUser, displayName: "Brayden/41/High school" }, __accountId: ACCT }], hasMore: false }],
        pageParams: [null],
      });
    });
    await waitFor(() => expect(screen.queryAllByText("Brayden/41/High school").length).toBeGreaterThan(0));
    expect(screen.queryByText("Brayden")).toBeNull();
  });
});
