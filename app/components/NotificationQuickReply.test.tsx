import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const send = vi.fn();
const retry = vi.fn();
const cancelOptimistic = vi.fn();
const sendOpts = vi.fn();
const thread: { data?: Array<{ id: number; _tempId?: number; _pending?: boolean }> } = {};
vi.mock("@/hooks/useChatMessages", () => ({ useChatMessages: () => thread }));
vi.mock("@/hooks/useSendMessage", () => ({
  useSendMessage: (o: unknown) => { sendOpts(o); return { send, cancelOptimistic, retry, inflight: 0 }; },
}));
vi.mock("@/lib/relay", () => ({ relay: { get: async () => ({ id: 77, name: "Ava" }) } }));

import { QuickReplyField } from "@/components/NotificationQuickReply";
import { clearSendStash, sendStash } from "@/lib/sendStash";

function mount() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={qc}><QuickReplyField accountId="a1" fanId={5} name="Bob" /></QueryClientProvider>);
}
const field = () => screen.getByLabelText("Reply to Bob") as HTMLInputElement;
const reply = (text: string) => {
  fireEvent.change(field(), { target: { value: text } });
  fireEvent.click(screen.getByRole("button", { name: "Send reply to Bob" }));
};

afterEach(() => {
  cleanup();
  send.mockReset();
  retry.mockReset();
  cancelOptimistic.mockReset();
  clearSendStash();
  sendOpts.mockReset();
  delete thread.data;
});

describe("QuickReplyField", () => {
  it("sent: Sent, line cleared", async () => {
    send.mockResolvedValue({ tempId: -1, failure: null, settled: Promise.resolve({ sent: true }) });
    mount();
    reply(" hi ");
    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("Sent"));
    expect(send).toHaveBeenCalledWith({ text: "hi" });
    expect(field().value).toBe("");
  });

  it("failed: the reason, line kept, failed bubble kept (no cancel)", async () => {
    const failure = { reason: "Fan blocked you" };
    send.mockResolvedValue({ tempId: -1, failure, settled: Promise.resolve({ sent: false, failure }) });
    mount();
    reply("hi");
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("Fan blocked you"));
    expect(cancelOptimistic).not.toHaveBeenCalled();
    expect(field().value).toBe("hi");
  });

  it("uncertain delivery blocks resubmitting the same line and keeps the failed bubble", async () => {
    const failure = { reason: "May have sent", uncertain: true } as const;
    sendStash.set(-1, { input: { text: "hi" }, opId: "op", files: [] });
    send.mockResolvedValueOnce({ tempId: -1, failure, settled: Promise.resolve({ sent: false, failure }) });
    send.mockResolvedValueOnce({ tempId: -2, failure: null, settled: Promise.resolve({ sent: true }) });
    mount();
    reply("hi");
    expect(await screen.findByRole("alert")).toHaveTextContent("May have sent");
    expect(screen.getByRole("button", { name: "Send reply to Bob" })).toBeDisabled();
    reply(" hi ");
    expect(send).toHaveBeenCalledTimes(1);
    expect(retry).not.toHaveBeenCalled();
    reply("different");
    expect(await screen.findByRole("status")).toHaveTextContent("Sent");
    expect(send).toHaveBeenCalledTimes(2);
    expect(cancelOptimistic).not.toHaveBeenCalled();
  });

  const failOnce = (text: string) => {
    const failure = { reason: "Fan blocked you" };
    send.mockImplementationOnce(async () => {
      sendStash.set(-1, { input: { text }, opId: "op", files: [] });
      return { tempId: -1, failure, settled: Promise.resolve({ sent: false, failure }) };
    });
  };

  it("fail, resend: one bubble, one send", async () => {
    failOnce("hi");
    retry.mockResolvedValue({ sent: true });
    mount();
    reply("hi");
    await waitFor(() => expect(screen.getByRole("alert")).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: "Send reply to Bob" }));
    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("Sent"));
    expect(send).toHaveBeenCalledTimes(1);
    expect(retry).toHaveBeenCalledWith(-1);
    expect(cancelOptimistic).not.toHaveBeenCalled();
  });

  it("fail, then another line: the failed bubble is dropped, the new line sent", async () => {
    failOnce("hi");
    send.mockResolvedValueOnce({ tempId: -2, failure: null, settled: Promise.resolve({ sent: true }) });
    mount();
    reply("hi");
    await waitFor(() => expect(screen.getByRole("alert")).toBeInTheDocument());
    reply("hello");
    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("Sent"));
    expect(cancelOptimistic).toHaveBeenCalledWith(-1);
    expect(send).toHaveBeenCalledTimes(2);
    expect(send).toHaveBeenLastCalledWith({ text: "hello" });
    expect(retry).not.toHaveBeenCalled();
  });

  it("fail, Thread Retry in flight, bell Reply: no second send", async () => {
    failOnce("hi");
    mount();
    reply("hi");
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("Fan blocked you"));
    thread.data = [{ id: -1, _tempId: -1, _pending: true }];
    fireEvent.click(screen.getByRole("button", { name: "Send reply to Bob" }));
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("Already sending from the chat."));
    expect(send).toHaveBeenCalledTimes(1);
    expect(retry).not.toHaveBeenCalled();
    expect(field().value).toBe("hi");
  });

  it("fail, Thread Retry sent it, bell Reply same line: no send, field cleared, not Sent", async () => {
    failOnce("hi");
    mount();
    reply("hi");
    await waitFor(() => expect(screen.getByRole("alert")).toBeInTheDocument());
    sendStash.sent(-1);
    thread.data = [{ id: 901, _tempId: -1 }];
    fireEvent.click(screen.getByRole("button", { name: "Send reply to Bob" }));
    await waitFor(() => expect(field().value).toBe(""));
    expect(send).toHaveBeenCalledTimes(1);
    expect(retry).not.toHaveBeenCalled();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("fail, Thread Discard, bell Reply same line: exactly one send", async () => {
    failOnce("hi");
    send.mockResolvedValueOnce({ tempId: -2, failure: null, settled: Promise.resolve({ sent: true }) });
    mount();
    reply("hi");
    await waitFor(() => expect(screen.getByRole("alert")).toBeInTheDocument());
    sendStash.discard(-1);
    thread.data = [];
    fireEvent.click(screen.getByRole("button", { name: "Send reply to Bob" }));
    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("Sent"));
    expect(send).toHaveBeenCalledTimes(2);
    expect(send).toHaveBeenLastCalledWith({ text: "hi" });
    expect(retry).not.toHaveBeenCalled();
  });

  it("discarded mid-way (sent false, no failure) is not Sent", async () => {
    send.mockResolvedValue({ tempId: -1, failure: null, settled: Promise.resolve({ sent: false }) });
    mount();
    reply("hi");
    await waitFor(() => expect(screen.getByRole("alert")).toBeInTheDocument());
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("a throw frees the field", async () => {
    send.mockRejectedValue(new Error("offline"));
    mount();
    reply("hi");
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("offline"));
    expect(field().disabled).toBe(false);
  });

  it("armed from the plain line: starts with its text, focused, caret at the end", () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={qc}><QuickReplyField accountId="a1" fanId={5} name="Bob" initialText="he" autoFocus /></QueryClientProvider>);
    expect(field().value).toBe("he");
    expect(field()).toHaveFocus();
    expect(field().selectionStart).toBe(2);
    expect(screen.getByRole("button", { name: "Send reply to Bob" })).toBeEnabled();
  });

  it("an emoji goes in at the caret", async () => {
    mount();
    fireEvent.change(field(), { target: { value: "ab" } });
    field().setSelectionRange(1, 1);
    fireEvent.click(screen.getByRole("button", { name: "Emoji picker" }));
    const pick = await waitFor(() => document.querySelector<HTMLButtonElement>('button[title^="Insert "]')!);
    const emoji = pick.textContent ?? "";
    fireEvent.click(pick);
    expect(field().value).toBe(`a${emoji}b`);
  });

  it("sends as the Creator (the bubble sits on our side)", async () => {
    mount();
    await waitFor(() => expect(sendOpts).toHaveBeenLastCalledWith(expect.objectContaining({ fromUserId: 77, fromUserName: "Ava" })));
  });
});
