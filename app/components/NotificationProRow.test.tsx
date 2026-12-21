import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";

const chatReads = vi.hoisted(() => vi.fn(() => ({ data: [] })));
vi.mock("@/hooks/useChatMessages", () => ({ useChatMessages: chatReads }));
vi.mock("@/hooks/useSendMessage", () => ({
  useSendMessage: () => ({ send: vi.fn(), cancelOptimistic: vi.fn(), retry: vi.fn(), inflight: 0 }),
}));
const relayGet = vi.hoisted(() => vi.fn(async () => ({ id: 77, name: "Ava" })));
vi.mock("@/lib/relay", () => ({ relay: { get: relayGet } }));

import { chatterAccountsQuery } from "@/lib/chatterAccounts";
import { makeTestQueryClient, renderWithProviders } from "@/test-utils";
import { ProRow } from "./NotificationProRow";

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

const tip = {
  id: 1, type: "tip", createdAt: new Date(2026, 11, 3, 23, 56).toISOString(),
  text: 'sent you a <a href="/my/chats/chat/7">$5.00 tip</a>',
  user: { id: 7, name: "Ann", username: "ann", listsStates: [
    { id: 1, name: "Recent (last 24 hours)", hasUser: true }, { id: 2, name: "VIP", hasUser: false },
  ] },
};

function renderRow(ui: Parameters<typeof renderWithProviders>[0], platform = "onlyfans") {
  const client = makeTestQueryClient();
  client.setQueryData(chatterAccountsQuery.queryKey, [{ account_id: "a1", platform }]);
  return renderWithProviders(ui, client);
}

describe("ProRow", () => {
  it("lays out name, @handle, lists, text with the link as plain text, and the dated line", () => {
    renderRow(<ProRow n={tip} accountId="a1" accountLabel={null} />);
    expect(screen.getByText("Ann")).toBeInTheDocument();
    expect(screen.getByText("@ann")).toBeInTheDocument();
    expect(screen.getByText("Recent (last 24 hours)")).toBeInTheDocument();
    expect(screen.queryByText(/VIP/)).toBeNull();
    expect(screen.getByText("$5.00 tip").tagName).toBe("SPAN");
    expect(screen.queryByRole("link")).toBeNull();
    expect(screen.getByText("Dec. 3, 2026 at 11:56 PM")).toBeInTheDocument();
  });

  it("the reply line reads no chat until the first keystroke", async () => {
    renderRow(<ProRow n={tip} accountId="a1" accountLabel={null} />);
    await screen.findByRole("button", { name: "Emoji picker" });
    expect(chatReads).not.toHaveBeenCalled();
    expect(relayGet).not.toHaveBeenCalled();

    const line = screen.getByLabelText("Reply to Ann");
    fireEvent.focus(line);
    expect(chatReads).not.toHaveBeenCalled();
    expect(relayGet).not.toHaveBeenCalled();

    fireEvent.change(line, { target: { value: "h" } });
    await waitFor(() => expect(chatReads).toHaveBeenCalledWith({ accountId: "a1", fanId: 7, enabled: true }));
    expect(screen.getByLabelText("Reply to Ann")).toHaveFocus();
  });

  it("typing before the field loads keeps the text; Reply lights up", async () => {
    renderRow(<ProRow n={tip} accountId="a1" accountLabel={null} />);
    expect(screen.getByRole("button", { name: "Send reply to Ann" })).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Reply to Ann"), { target: { value: "hey" } });
    await waitFor(() => expect(chatReads).toHaveBeenCalled());
    expect(screen.getByLabelText("Reply to Ann")).toHaveValue("hey");
    expect(screen.getByRole("button", { name: "Send reply to Ann" })).toBeEnabled();
  });

  it("a Privacy DM offers Quick Reply and Open Chat without reading the thread", () => {
    const onOpenFan = vi.fn();
    renderRow(<ProRow n={{ ...tip, type: "message" }} accountId="a1" accountLabel={null} onOpenFan={onOpenFan} />, "privacy");
    expect(screen.getByLabelText("Reply to Ann")).toBeInTheDocument();
    expect(chatReads).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Open chat with Ann" }));
    expect(onOpenFan).toHaveBeenCalledWith({ accountId: "a1", fanId: 7, name: "Ann" });
  });

  it("a responded row: who answered, no reply line, the open-chat button", () => {
    const onOpenFan = vi.fn();
    renderRow(<ProRow n={{ ...tip, respondedBy: "" }} accountId="a1" accountLabel="Creator One" onOpenFan={onOpenFan} />);
    expect(screen.getByText("A teammate responded to the notification")).toBeInTheDocument();
    expect(screen.queryByLabelText("Reply to Ann")).toBeNull();
    expect(screen.getByText("Creator One")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Open chat with Ann" }));
    expect(onOpenFan).toHaveBeenCalledWith({ accountId: "a1", fanId: 7, name: "Ann" });
  });

  it("strips a repeated leading fan name from the notification body", () => {
    renderRow(<ProRow n={{ ...tip, text: "Ann sent you a $5.00 tip" }} accountId="a1" accountLabel={null} />);
    expect(screen.getByText("sent you a $5.00 tip")).toBeInTheDocument();
    expect(screen.getAllByText("Ann")).toHaveLength(1);
  });
});
