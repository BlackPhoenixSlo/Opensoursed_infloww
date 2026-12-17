import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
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
import { MassSendingCards } from "./MassSendingCard";

const T0 = new Date("2026-12-16T12:00:00Z").getTime();
const q = (over: Partial<MassQueueSending> = {}): MassQueueSending => ({
  queueId: 7, accountId: "of-1", total: 42, startedAt: T0, done: false, ...over,
});
const show = (sending: MassQueueSending[], accountIds = ["of-1", "fy-1"]) => {
  progress.sending = sending;
  return renderWithProviders(<MassSendingCards accountIds={accountIds} />);
};

const flush = () => act(() => vi.advanceTimersByTimeAsync(0));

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
  it("shows count, relative time and In progress…, ticking on one shared interval", () => {
    const spy = vi.spyOn(window, "setInterval");
    show([q(), q({ queueId: 8, total: 1 })]);
    expect(screen.getByText("Message sent to 42 people")).toBeInTheDocument();
    expect(screen.getByText("Message sent to 1 person")).toBeInTheDocument();
    expect(screen.getAllByText("12s ago")).toHaveLength(2);
    expect(screen.getAllByText("In progress…")).toHaveLength(2);
    expect(spy.mock.calls.filter(([, ms]) => ms === 1000)).toHaveLength(1);
    act(() => { vi.advanceTimersByTime(3000); });
    expect(screen.getAllByText("15s ago")).toHaveLength(2);
  });

  it("unknown count reads Sending message…", () => {
    show([q({ total: null })]);
    expect(screen.getByText("Sending message…")).toBeInTheDocument();
  });

  it("caps at 3 cards then +N more", () => {
    show([1, 2, 3, 4, 5].map((n) => q({ queueId: n })));
    expect(screen.getAllByText("In progress…")).toHaveLength(3);
    expect(screen.getByText("+2 more")).toBeInTheDocument();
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
});
