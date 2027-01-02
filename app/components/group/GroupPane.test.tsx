import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";

import { renderWithProviders } from "@/test-utils";
import { clearChatDrafts, readChatDraft } from "@/lib/chatDrafts";

const sendMock = vi.fn(async () => ({ ok: true }));
vi.mock("@/hooks/useSendMessage", () => ({
  useSendMessage: () => ({ send: sendMock }),
  useSendInflight: () => 0,
}));
vi.mock("@/hooks/useChatMessages", () => ({
  useChatMessages: () => ({ data: [], isLoading: false, isError: false, error: null, refresh: vi.fn() }),
}));
vi.mock("@/hooks/useAccounts", () => ({ useAccountLabel: (id: string) => `Creator ${id}` }));
vi.mock("@/hooks/useCan", () => ({ useAccountPlatform: () => "onlyfans" }));
vi.mock("@/hooks/useAccountRow", () => ({ useAccountCan: () => false }));
vi.mock("@/components/chat/OnlineDot", () => ({ FanOnlineDot: () => null }));
vi.mock("@/lib/relay", async (orig) => ({
  ...(await orig<typeof import("@/lib/relay")>()),
  relay: {
    get: vi.fn(async () => ({ id: 99, name: "Creator" })),
    post: vi.fn(async () => ({})),
  },
}));

import { GroupPane } from "./GroupPane";

const ACCT = "100000001";
const FAN_1 = 200000001;
const FAN_2 = 200000002;

beforeEach(() => {
  sendMock.mockClear();
  clearChatDrafts();
});
afterEach(() => {
  cleanup();
  clearChatDrafts();
});

describe("GroupPane drafts", () => {
  it("keeps each pane's draft across unmount/remount (mobile tab switch / resize) without mixing panes", () => {
    const first = renderWithProviders(<GroupPane accountId={ACCT} fanId={FAN_1} onClose={() => {}} />);
    const ta1 = screen.getByRole("textbox") as HTMLTextAreaElement;
    fireEvent.change(ta1, { target: { value: "draft for fan one" } });
    expect(ta1.value).toBe("draft for fan one");
    first.unmount();

    const second = renderWithProviders(<GroupPane accountId={ACCT} fanId={FAN_2} onClose={() => {}} />);
    const ta2 = screen.getByRole("textbox") as HTMLTextAreaElement;
    expect(ta2.value).toBe("");
    fireEvent.change(ta2, { target: { value: "draft for fan two" } });
    second.unmount();

    renderWithProviders(<GroupPane accountId={ACCT} fanId={FAN_1} onClose={() => {}} />);
    expect((screen.getByRole("textbox") as HTMLTextAreaElement).value).toBe("draft for fan one");
    expect(readChatDraft(ACCT, FAN_2)).toBe("draft for fan two");
  });

  it("switching accountId/fanId props without remounting never leaks the previous fan's draft into the new pane", () => {
    const { rerender } = renderWithProviders(<GroupPane accountId={ACCT} fanId={FAN_1} onClose={() => {}} />);
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "only for fan one" } });

    rerender(<GroupPane accountId={ACCT} fanId={FAN_2} onClose={() => {}} />);
    expect((screen.getByRole("textbox") as HTMLTextAreaElement).value).toBe("");
    expect(readChatDraft(ACCT, FAN_2)).toBe("");
    expect(readChatDraft(ACCT, FAN_1)).toBe("only for fan one");
  });

  it("sending clears only that pane's draft", async () => {
    const first = renderWithProviders(<GroupPane accountId={ACCT} fanId={FAN_1} onClose={() => {}} />);
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "send me" } });
    first.unmount();

    const second = renderWithProviders(<GroupPane accountId={ACCT} fanId={FAN_2} onClose={() => {}} />);
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "keep me" } });
    second.unmount();

    renderWithProviders(<GroupPane accountId={ACCT} fanId={FAN_1} onClose={() => {}} />);
    fireEvent.click(screen.getByRole("button", { name: "send" }));
    await waitFor(() => expect(sendMock).toHaveBeenCalledWith({ text: "send me" }));
    expect(readChatDraft(ACCT, FAN_1)).toBe("");
    expect(readChatDraft(ACCT, FAN_2)).toBe("keep me");
  });
});
