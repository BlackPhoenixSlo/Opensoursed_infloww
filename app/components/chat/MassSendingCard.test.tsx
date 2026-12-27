import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, screen, within } from "@testing-library/react";

import type { MassQueueSending } from "@/hooks/useMassMessages";

const { relayDelete, progress, denied } = vi.hoisted(() => ({
  relayDelete: vi.fn(),
  denied: new Set<string>(),
  progress: { sending: [] as MassQueueSending[], dispatch: vi.fn() },
}));
vi.mock("@/lib/relay", () => ({ relay: { get: vi.fn(), post: vi.fn(), delete: (...a: unknown[]) => relayDelete(...a) } }));
const ROWS: Record<string, { nickname: string; platform: "onlyfans" | "fansly" }> = {
  "of-1": { nickname: "Alpha", platform: "onlyfans" },
  "fy-1": { nickname: "Fanslyer", platform: "fansly" },
};
vi.mock("@/hooks/useAccounts", () => ({
  useActiveAccounts: () => { throw new Error("card must not read the whole roster"); },
  useAccountLabel: (id: string) => ROWS[id]?.nickname || id,
}));
vi.mock("@/hooks/useAccountRow", async (orig) => ({
  ...(await orig<object>()),
  useAccountRow: (id: string) => (ROWS[id] ? { platform: ROWS[id].platform } : null),
}));
vi.mock("@/components/shell/useGrantedPages", () => ({ useActionAllowed: (action: string) => !denied.has(action) }));
vi.mock("@/hooks/useMassMessages", async (orig) => ({
  ...(await orig<typeof import("@/hooks/useMassMessages")>()),
  useMassQueueProgress: () => progress,
}));

import { renderWithProviders } from "@/test-utils";
import { MassSendingCards, massSendingListMod } from "./MassSendingCards";

const T0 = new Date("2026-12-16T12:00:00Z").getTime();
const q = (over: Partial<MassQueueSending> = {}): MassQueueSending => ({
  queueId: 7, accountId: "of-1", total: 42, startedAt: T0, done: false, ...over,
});
const show = (sending: MassQueueSending[], accountIds = ["of-1", "fy-1"]) => {
  progress.sending = sending;
  return renderWithProviders(<MassSendingCards accountIds={accountIds} />);
};

const flush = () => act(() => vi.advanceTimersByTimeAsync(0));

beforeAll(async () => { await massSendingListMod.preload(); });
beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: false });
  vi.setSystemTime(T0 + 12_000);
  relayDelete.mockReset();
  progress.dispatch = vi.fn();
  denied.clear();
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe("MassSendingCards", () => {
  it("shows single card count, relative time and In progress…, ticking on one shared interval", () => {
    const spy = vi.spyOn(window, "setInterval");
    show([q()]);
    expect(screen.getByText("Message sent to 42 people")).toBeInTheDocument();
    expect(screen.getByText("12s ago")).toBeInTheDocument();
    expect(screen.getByText("In progress…")).toBeInTheDocument();
    expect(spy.mock.calls.filter(([, ms]) => ms === 1000)).toHaveLength(1);
    act(() => { vi.advanceTimersByTime(3000); });
    expect(screen.getByText("15s ago")).toBeInTheDocument();
  });

  it("unknown count reads Sending message…", () => {
    show([q({ total: null })]);
    expect(screen.getByText("Sending message…")).toBeInTheDocument();
  });

  it("groups 2+ queues into one summary card and expands them in a floating popover", () => {
    const spy = vi.spyOn(window, "setInterval");
    show([q({ queueId: 1, total: 42 }), q({ queueId: 2, total: 1, accountId: "fy-1" })]);
    const toggle = screen.getByRole("button", { name: /2 messages sending/ });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(screen.getByText("43 people · In progress…")).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Sending mass messages" })).toBeNull();
    expect(spy.mock.calls.filter(([, ms]) => ms === 1000)).toHaveLength(1);

    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    const panel = screen.getByRole("region", { name: "Sending mass messages" });
    expect(within(panel).getByText("Message sent to 42 people")).toBeInTheDocument();
    expect(within(panel).getByText("Message sent to 1 person")).toBeInTheDocument();
    expect(within(panel).getByText("Alpha · In progress…")).toBeInTheDocument();
    expect(within(panel).getByText("Fanslyer · In progress…")).toBeInTheDocument();

    act(() => { vi.advanceTimersByTime(3000); });
    expect(screen.getAllByText("15s ago")).toHaveLength(3);

    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("region", { name: "Sending mass messages" })).toBeNull();
  });

  it("an open group that shrinks to one card starts closed when it groups again", () => {
    const two = [q({ queueId: 1 }), q({ queueId: 2, accountId: "fy-1" })];
    const view = show(two);
    fireEvent.click(screen.getByRole("button", { name: /2 messages sending/ }));
    expect(screen.getByRole("region", { name: "Sending mass messages" })).toBeInTheDocument();
    progress.sending = [q({ queueId: 1 })];
    view.rerender(<MassSendingCards accountIds={["of-1", "fy-1"]} />);
    progress.sending = [q({ queueId: 1 }), q({ queueId: 3, accountId: "fy-1" })];
    view.rerender(<MassSendingCards accountIds={["of-1", "fy-1"]} />);
    expect(screen.getByRole("button", { name: /2 messages sending/ })).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("region", { name: "Sending mass messages" })).toBeNull();
  });

  it("grouped popover stays open while Unsend confirm is open, then cancels the chosen queue", async () => {
    relayDelete.mockResolvedValue({});
    show([q({ queueId: 1, total: 42 }), q({ queueId: 2, total: 10 })]);
    fireEvent.click(screen.getByRole("button", { name: /2 messages sending/ }));
    const panel = screen.getByRole("region", { name: "Sending mass messages" });
    fireEvent.click(within(panel).getAllByRole("button", { name: "Unsend" })[1]);
    const dialog = screen.getByRole("dialog");
    fireEvent.pointerDown(dialog);
    expect(screen.getByRole("region", { name: "Sending mass messages" })).toBeInTheDocument();
    await act(async () => { fireEvent.click(within(dialog).getByRole("button", { name: "Unsend" })); });
    await flush();
    expect(relayDelete).toHaveBeenCalledWith("/api/of/v2/messages/queue/2", { accountId: "of-1" });
    expect(progress.dispatch).toHaveBeenCalledWith(expect.objectContaining({ type: "canceled", queueId: 2 }));
  });

  it("grouped summary reflects mixed and all-sent states", () => {
    show([q({ queueId: 1, done: false }), q({ queueId: 2, done: true, doneAt: T0 + 12_000 })]);
    expect(screen.getByText("2 mass messages")).toBeInTheDocument();
    expect(screen.getByText("1 in progress · 1 sent")).toBeInTheDocument();
  });

  it("renders nothing when idle", () => {
    const { container } = show([]);
    expect(container).toBeEmptyDOMElement();
  });

  it("done → Sent, dismissed after ~10 s", () => {
    show([q({ done: true, doneAt: T0 + 12_000 })]);
    expect(screen.getByText("Sent")).toBeInTheDocument();
    expect(screen.queryByText("In progress…")).toBeNull();
    act(() => { vi.advanceTimersByTime(9_000); });
    expect(progress.dispatch).not.toHaveBeenCalled();
    act(() => { vi.advanceTimersByTime(1_500); });
    expect(progress.dispatch).toHaveBeenCalledWith({ type: "dismissed", queueId: 7 });
  });

  it("Unsend confirm Cancel makes no call; confirm text names the creator", async () => {
    show([q()]);
    fireEvent.click(screen.getByRole("button", { name: "Unsend" }));
    const dialog = screen.getByRole("dialog");
    expect(dialog).toHaveTextContent(/Alpha/);
    expect(dialog).toHaveTextContent(/EVERY recipient/);
    expect(dialog).toHaveTextContent(/can't be undone/);
    await act(async () => { fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" })); });
    expect(relayDelete).not.toHaveBeenCalled();
  });

  it("Unsend confirm OK cancels once, disabled while pending, then dispatches canceled", async () => {
    let resolve!: (v: unknown) => void;
    relayDelete.mockReturnValue(new Promise((r) => { resolve = r; }));
    show([q()]);
    fireEvent.click(screen.getByRole("button", { name: "Unsend" }));
    await act(async () => { fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Unsend" })); });
    await flush();
    const btn = screen.getByRole("button", { name: "Unsend" });
    expect(btn).toBeDisabled();
    fireEvent.click(btn);
    expect(relayDelete).toHaveBeenCalledTimes(1);
    expect(relayDelete).toHaveBeenCalledWith("/api/of/v2/messages/queue/7", { accountId: "of-1" });
    await act(async () => { resolve({}); });
    await flush();
    expect(progress.dispatch).toHaveBeenCalledWith(expect.objectContaining({ type: "canceled", queueId: 7 }));
  });

  it("Unsend failure shows the error inline and re-enables", async () => {
    relayDelete.mockRejectedValue(new Error("OF said no"));
    show([q()]);
    fireEvent.click(screen.getByRole("button", { name: "Unsend" }));
    await act(async () => { fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Unsend" })); });
    await flush();
    expect(screen.getByRole("alert")).toHaveTextContent("OF said no");
    expect(screen.getByRole("button", { name: "Unsend" })).toBeEnabled();
    expect(progress.dispatch).not.toHaveBeenCalled();
  });

  it("a held-back unsend reads as plain words, never as its code", async () => {
    relayDelete.mockRejectedValue(new Error("not_built:unsend_mass_message"));
    show([q()]);
    fireEvent.click(screen.getByRole("button", { name: "Unsend" }));
    await act(async () => { fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Unsend" })); });
    await flush();
    expect(screen.getByRole("alert")).toHaveTextContent("unsend mass message: not available on this platform yet");
  });

  it("every done queue past the 3-card cap is dismissed after ~10 s", () => {
    show([1, 2, 3, 4, 5].map((n) => q({ queueId: n, done: true, doneAt: T0 + 12_000 })));
    act(() => { vi.advanceTimersByTime(10_500); });
    for (const n of [1, 2, 3, 4, 5]) expect(progress.dispatch).toHaveBeenCalledWith({ type: "dismissed", queueId: n });
  });

  it("done card is not dismissed while its confirm is open; Cancel restarts the 10 s", async () => {
    show([q({ done: true, doneAt: T0 + 12_000 })]);
    fireEvent.click(screen.getByRole("button", { name: "Unsend" }));
    act(() => { vi.advanceTimersByTime(30_000); });
    expect(progress.dispatch).not.toHaveBeenCalled();
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    await act(async () => { fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Cancel" })); });
    act(() => { vi.advanceTimersByTime(9_000); });
    expect(progress.dispatch).not.toHaveBeenCalled();
    act(() => { vi.advanceTimersByTime(1_500); });
    expect(progress.dispatch).toHaveBeenCalledWith({ type: "dismissed", queueId: 7 });
  });

  it("done card is not dismissed while DELETE is pending; failure stays shown ~10 s", async () => {
    let reject!: (e: Error) => void;
    relayDelete.mockReturnValue(new Promise((_r, j) => { reject = j; }));
    show([q({ done: true, doneAt: T0 + 12_000 })]);
    fireEvent.click(screen.getByRole("button", { name: "Unsend" }));
    await act(async () => { fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Unsend" })); });
    await act(() => vi.advanceTimersByTimeAsync(30_000));
    expect(progress.dispatch).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Unsend" })).toBeDisabled();
    await act(async () => { reject(new Error("OF said no")); });
    await flush();
    expect(screen.getByRole("alert")).toHaveTextContent("OF said no");
    act(() => { vi.advanceTimersByTime(9_000); });
    expect(progress.dispatch).not.toHaveBeenCalled();
    act(() => { vi.advanceTimersByTime(1_500); });
    expect(progress.dispatch).toHaveBeenCalledWith({ type: "dismissed", queueId: 7 });
  });

  it("Fansly (lacks mass_message) has no Unsend", () => {
    show([q({ accountId: "fy-1" })]);
    expect(screen.getByText("In progress…")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Unsend" })).toBeNull();
  });

  it("chatter denied the mass-message action has no Unsend", () => {
    denied.add("mass-message");
    show([q()]);
    expect(screen.getByText("In progress…")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Unsend" })).toBeNull();
  });

  it("Escape does not collapse the expanded list while the Unsend confirm dialog is open", async () => {
    show([q({ queueId: 1, total: 42 }), q({ queueId: 2, total: 10, accountId: "of-1" })]);
    fireEvent.click(screen.getByRole("button", { name: /2 messages sending/ }));
    expect(screen.getByRole("region", { name: "Sending mass messages" })).toBeInTheDocument();
    fireEvent.click(screen.getAllByRole("button", { name: "Unsend" })[0]);
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    await act(async () => {
      fireEvent.keyDown(document, { key: "Escape" });
    });
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.getByRole("region", { name: "Sending mass messages" })).toBeInTheDocument();
  });
});
