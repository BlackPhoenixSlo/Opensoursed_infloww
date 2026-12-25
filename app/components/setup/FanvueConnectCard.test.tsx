import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { act, cleanup, fireEvent, screen, waitFor } from "@testing-library/react";

import { renderWithProviders } from "@/test-utils";

vi.mock("@/lib/relay", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/relay")>()),
  relay: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() },
}));

import FanvueConnectCard, { KEYS_PAGE } from "@/components/setup/FanvueConnectCard";
import { LINK_DEADLINE_MS, POLL_TIMEOUT_MS, takeLinkContext, type LinkContext } from "@/components/setup/fanvueConnect";
import { relay, RelayError } from "@/lib/relay";

const relayGet = relay.get as unknown as Mock;
const relayPost = relay.post as unknown as Mock;
const AUTH = "https://auth.fanvue.com/oauth2/auth?state=s";
const START_PATH = "/admin/fanvue/link/start";
const realLocation = window.location;
const realUA = navigator.userAgent;
let assign: Mock;

function standaloneIos(on: boolean) {
  Object.defineProperty(navigator, "userAgent", { configurable: true, value: on ? "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0)" : realUA });
  Object.defineProperty(navigator, "standalone", { configurable: true, value: on });
}

beforeEach(() => {
  relayGet.mockReset();
  relayPost.mockReset();
  assign = vi.fn();
  Object.defineProperty(window, "location", { configurable: true, value: { ...realLocation, assign } });
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  standaloneIos(false);
  Object.defineProperty(window, "location", { configurable: true, value: realLocation });
});

const button = () => screen.getByRole("button", { name: "Connect with Fanvue" });
const fakePopup = () => ({ location: { href: "about:blank" }, opener: null as unknown, closed: false, close: vi.fn() });
const WINDOW_CLOSED = "The Fanvue window was closed before the link finished. Try again.";

async function withFakeTimers(run: () => Promise<void>) {
  vi.useFakeTimers();
  try {
    await run();
  } finally {
    vi.useRealTimers();
  }
}
const tick = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });

describe("FanvueConnectCard", () => {
  it("opens about:blank inside the click, then sends that window to the authorize URL", async () => {
    let resolve!: (v: unknown) => void;
    relayPost.mockReturnValue(new Promise((r) => { resolve = r; }));
    relayGet.mockReturnValue(new Promise(() => {}));
    const popup = { location: { href: "about:blank" }, opener: {} as unknown, close: vi.fn() };
    const open = vi.spyOn(window, "open").mockReturnValue(popup as unknown as Window);
    renderWithProviders(<FanvueConnectCard expectedAccountId="00000000-0000-4000-8000-000000000001" />);

    fireEvent.click(button());
    expect(open).toHaveBeenCalledWith("about:blank", "_blank");
    expect(popup.opener).toBeNull();
    const accountId = "00000000-0000-4000-8000-000000000001";
    expect(relayPost).toHaveBeenCalledWith(START_PATH, { expected_account_id: accountId }, { cellAccountId: accountId }, expect.anything());
    expect(popup.location.href).toBe("about:blank");

    await act(async () => { resolve({ link_id: "L1", authorize_url: AUTH }); });
    expect(popup.location.href).toBe(AUTH);
    expect(assign).not.toHaveBeenCalled();
    expect(await screen.findByText(/Approve on Fanvue/)).toBeInTheDocument();
  });

  it("in iOS standalone opens no window, keeps the wizard context for the return and navigates this one", async () => {
    standaloneIos(true);
    relayPost.mockResolvedValue({ link_id: "L1", authorize_url: AUTH });
    relayGet.mockReturnValue(new Promise(() => {}));
    const open = vi.spyOn(window, "open");
    const ctx: LinkContext = { fresh: true, details: { name: "Bella", gender: "Female" } };
    renderWithProviders(<FanvueConnectCard context={ctx} />);

    fireEvent.click(button());
    await waitFor(() => expect(assign).toHaveBeenCalledWith(AUTH));
    expect(open).not.toHaveBeenCalled();
    expect(relayPost).toHaveBeenCalledWith(START_PATH, {}, undefined, expect.anything());
    expect(takeLinkContext("L1")).toEqual(ctx);
  });

  it("closing the card during start closes the blank window and ignores the late start answer", async () => {
    let resolve!: (v: unknown) => void;
    relayPost.mockReturnValue(new Promise((r) => { resolve = r; }));
    const popup = { location: { href: "about:blank" }, opener: null, closed: false, close: vi.fn() };
    vi.spyOn(window, "open").mockReturnValue(popup as unknown as Window);
    const { unmount } = renderWithProviders(<FanvueConnectCard />);

    fireEvent.click(button());
    unmount();
    expect(popup.close).toHaveBeenCalled();
    await act(async () => { resolve({ link_id: "L1", authorize_url: AUTH }); });
    expect(popup.location.href).toBe("about:blank");
    expect(assign).not.toHaveBeenCalled();
    expect(relayGet).not.toHaveBeenCalled();
  });

  it("a blank window closed before start answers is a retryable error, never polling", () => withFakeTimers(async () => {
    let resolve!: (v: unknown) => void;
    relayPost.mockReturnValue(new Promise((r) => { resolve = r; }));
    const popup = { location: { href: "about:blank" }, opener: null, closed: false, close: vi.fn() };
    vi.spyOn(window, "open").mockReturnValue(popup as unknown as Window);
    renderWithProviders(<FanvueConnectCard />);

    fireEvent.click(button());
    popup.closed = true;
    await act(async () => { resolve({ link_id: "L1", authorize_url: AUTH }); });
    expect(screen.getByText(WINDOW_CLOSED)).toBeInTheDocument();
    expect(popup.location.href).toBe("about:blank");
    expect(button()).toBeEnabled();
    await tick(1700);
    expect(relayGet).not.toHaveBeenCalled();
  }));

  it("Start over closes the consent window of the earlier attempt", async () => {
    relayPost.mockResolvedValue({ link_id: "L1", authorize_url: AUTH });
    relayGet.mockReturnValue(new Promise(() => {}));
    const popup = { location: { href: "about:blank" }, opener: null, closed: false, close: vi.fn() };
    vi.spyOn(window, "open").mockReturnValue(popup as unknown as Window);
    renderWithProviders(<FanvueConnectCard />);

    fireEvent.click(button());
    fireEvent.click(await screen.findByRole("button", { name: "Start over" }));
    expect(popup.close).toHaveBeenCalled();
    expect(button()).toBeEnabled();
  });

  it("a stalled poll is aborted after its timeout and retried", async () => {
    vi.useFakeTimers();
    try {
      relayGet
        .mockImplementationOnce((_p: string, _c: unknown, signal?: AbortSignal) => new Promise((_r, reject) => {
          signal?.addEventListener("abort", () => reject(new DOMException("timed out", "TimeoutError")));
        }))
        .mockResolvedValueOnce({ state: "linked", account_id: "acc-1" });
      const onLinked = vi.fn();
      renderWithProviders(<FanvueConnectCard onLinked={onLinked} resume={{ linkId: "L9" }} />);
      await act(async () => { await vi.advanceTimersByTimeAsync(1500); });
      expect(relayGet).toHaveBeenCalledTimes(1);
      await act(async () => { await vi.advanceTimersByTimeAsync(POLL_TIMEOUT_MS); });
      await act(async () => { await vi.advanceTimersByTimeAsync(1500); });
      expect(relayGet).toHaveBeenCalledTimes(2);
      expect(onLinked).toHaveBeenCalledWith("acc-1");
    } finally {
      vi.useRealTimers();
    }
  });

  it("a stalled start is aborted after its timeout, closes the blank window and can start again", async () => {
    vi.useFakeTimers();
    try {
      relayPost.mockImplementation((_p: string, _b: unknown, _c: unknown, signal?: AbortSignal) => new Promise((_r, reject) => {
        signal?.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError")));
      }));
      const popup = { location: { href: "about:blank" }, opener: null, closed: false, close: vi.fn() };
      vi.spyOn(window, "open").mockReturnValue(popup as unknown as Window);
      renderWithProviders(<FanvueConnectCard />);

      fireEvent.click(button());
      expect(button()).toBeDisabled();
      await act(async () => { await vi.advanceTimersByTimeAsync(POLL_TIMEOUT_MS); });
      expect(screen.getByText("The Relay did not answer. Try again.")).toBeInTheDocument();
      expect(popup.close).toHaveBeenCalled();
      expect(button()).toBeEnabled();
    } finally {
      vi.useRealTimers();
    }
  });

  it("a retry after a failed link closes the earlier consent window first", () => withFakeTimers(async () => {
    relayPost.mockResolvedValueOnce({ link_id: "L1", authorize_url: AUTH }).mockReturnValueOnce(new Promise(() => {}));
    relayGet.mockRejectedValue(new RelayError(404, { detail: "gone" }));
    const first = { location: { href: "about:blank" }, opener: null, closed: false, close: vi.fn() };
    const second = { location: { href: "about:blank" }, opener: null, closed: false, close: vi.fn() };
    const open = vi.spyOn(window, "open").mockReturnValueOnce(first as unknown as Window).mockReturnValueOnce(second as unknown as Window);
    renderWithProviders(<FanvueConnectCard />);

    fireEvent.click(button());
    await tick(0);
    await tick(1500);
    expect(screen.getByText("The Fanvue link expired. Try again.")).toBeInTheDocument();
    expect(first.close).toHaveBeenCalled();
    fireEvent.click(button());
    expect(open).toHaveBeenCalledTimes(2);
    expect(second.close).not.toHaveBeenCalled();
  }));

  it("a double click before React commits opens one window and one start", () => {
    relayPost.mockReturnValue(new Promise(() => {}));
    const open = vi.spyOn(window, "open").mockReturnValue(fakePopup() as unknown as Window);
    renderWithProviders(<FanvueConnectCard />);
    const b = button();
    act(() => { b.click(); b.click(); });
    expect(open).toHaveBeenCalledTimes(1);
    expect(relayPost).toHaveBeenCalledTimes(1);
  });

  it("unmounting during start aborts the start request", () => {
    let signal: AbortSignal | undefined;
    relayPost.mockImplementation((_p: string, _b: unknown, _c: unknown, s?: AbortSignal) => { signal = s; return new Promise(() => {}); });
    vi.spyOn(window, "open").mockReturnValue(fakePopup() as unknown as Window);
    const { unmount } = renderWithProviders(<FanvueConnectCard />);
    fireEvent.click(button());
    expect(signal?.aborted).toBe(false);
    unmount();
    expect(signal?.aborted).toBe(true);
  });

  it("a navigation that throws fails like a refused start: window closed, no polling, retryable", () => withFakeTimers(async () => {
    relayPost.mockResolvedValue({ link_id: "L1", authorize_url: AUTH });
    const popup = {
      opener: null, closed: false, close: vi.fn(),
      location: { set href(_v: string) { throw new Error("navigation_blocked"); } },
    };
    vi.spyOn(window, "open").mockReturnValue(popup as unknown as Window);
    renderWithProviders(<FanvueConnectCard />);
    fireEvent.click(button());
    await tick(0);
    expect(screen.getByText("Fanvue link failed (navigation_blocked).")).toBeInTheDocument();
    expect(popup.close).toHaveBeenCalled();
    expect(button()).toBeEnabled();
    await tick(1700);
    expect(relayGet).not.toHaveBeenCalled();
  }));

  it("a consent window closed by hand gets one final read; still pending reads window_closed and stops being busy", () => withFakeTimers(async () => {
    relayPost.mockResolvedValue({ link_id: "L1", authorize_url: AUTH });
    relayGet.mockResolvedValue({ state: "pending" });
    const popup = fakePopup();
    vi.spyOn(window, "open").mockReturnValue(popup as unknown as Window);
    const onBusy = vi.fn();
    renderWithProviders(<FanvueConnectCard onBusy={onBusy} />);
    fireEvent.click(button());
    await tick(0);
    expect(onBusy).toHaveBeenLastCalledWith(true);
    popup.closed = true;
    await tick(500);
    await tick(0);
    expect(relayGet).toHaveBeenCalledTimes(1);
    expect(screen.getByText(WINDOW_CLOSED)).toBeInTheDocument();
    expect(onBusy).toHaveBeenLastCalledWith(false);
    expect(button()).toBeEnabled();
    await tick(10_000);
    expect(relayGet).toHaveBeenCalledTimes(1);
  }));

  it("a consent window that closes itself after success reads linked on the final read", () => withFakeTimers(async () => {
    relayPost.mockResolvedValue({ link_id: "L1", authorize_url: AUTH });
    relayGet.mockResolvedValue({ state: "linked", account_id: "acc-1" });
    const popup = fakePopup();
    vi.spyOn(window, "open").mockReturnValue(popup as unknown as Window);
    const onLinked = vi.fn();
    renderWithProviders(<FanvueConnectCard onLinked={onLinked} />);
    fireEvent.click(button());
    await tick(0);
    popup.closed = true;
    await tick(500);
    await tick(0);
    expect(relayGet).toHaveBeenCalledTimes(1);
    expect(onLinked).toHaveBeenCalledWith("acc-1");
  }));

  it("a poll error closes the consent window", () => withFakeTimers(async () => {
    relayPost.mockResolvedValue({ link_id: "L1", authorize_url: AUTH });
    relayGet.mockResolvedValue({ state: "error", error: "account_mismatch" });
    const popup = fakePopup();
    vi.spyOn(window, "open").mockReturnValue(popup as unknown as Window);
    renderWithProviders(<FanvueConnectCard />);
    fireEvent.click(button());
    await tick(0);
    await tick(1500);
    expect(screen.getByText("That Fanvue account is not the creator being relinked.")).toBeInTheDocument();
    expect(popup.close).toHaveBeenCalled();
  }));

  it("stalled polls time out 10 minutes after the start, not after a poll count", () => withFakeTimers(async () => {
    relayGet.mockImplementation((_p: string, _c: unknown, signal?: AbortSignal) => new Promise((_r, reject) => {
      signal?.addEventListener("abort", () => reject(new DOMException("timed out", "TimeoutError")));
    }));
    renderWithProviders(<FanvueConnectCard resume={{ linkId: "L9" }} />);
    for (let t = 0; t < LINK_DEADLINE_MS - 1000; t += 1000) await tick(1000);
    expect(screen.queryByText(/got no answer in 10 minutes/)).toBeNull();
    expect(relayGet.mock.calls.length).toBeLessThan(40);
    await tick(1000);
    await tick(0);
    expect(screen.getByText("The Fanvue link got no answer in 10 minutes. Try again.")).toBeInTheDocument();
    expect(button()).toBeEnabled();
  }));

  it("a 401 while polling reads as a lost session at once", () => withFakeTimers(async () => {
    relayGet.mockRejectedValue(new RelayError(401, { detail: "not signed in" }));
    renderWithProviders(<FanvueConnectCard resume={{ linkId: "L9" }} />);
    await tick(1500);
    expect(screen.getByText("Your session expired during the Fanvue link. Sign in and try again."))
      .toBeInTheDocument();
    expect(relayGet).toHaveBeenCalledTimes(1);
  }));

  it("a not_configured start shows the Setup → Keys link and closes the blank window", async () => {
    relayPost.mockRejectedValue(new RelayError(503, {
      detail: { error: "fanvue_app_not_configured", state: "not_configured", message: "Fanvue app not configured: set its client ID and secret in Setup → Keys" },
    }));
    const popup = { location: { href: "about:blank" }, opener: null, close: vi.fn() };
    vi.spyOn(window, "open").mockReturnValue(popup as unknown as Window);
    renderWithProviders(<FanvueConnectCard />);

    fireEvent.click(button());
    expect(await screen.findByText("Fanvue app not configured.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Setup → Keys" })).toHaveAttribute("href", KEYS_PAGE);
    await waitFor(() => expect(popup.close).toHaveBeenCalled());
    expect(button()).toBeEnabled();
  });

  it("a refused start reads a plain sentence, not the refusal's code", async () => {
    relayPost.mockRejectedValue(new RelayError(409, { detail: { error: "not_owner" } }, '{"error":"not_owner"}'));
    vi.spyOn(window, "open").mockReturnValue(fakePopup() as unknown as Window);
    renderWithProviders(<FanvueConnectCard />);
    fireEvent.click(button());
    expect(await screen.findByText(/isn't yours to link here/)).toBeInTheDocument();
    expect(document.body.textContent).not.toContain("not_owner");
  });

  it("polls the link until linked and hands the account id up", () => withFakeTimers(async () => {
    relayPost.mockResolvedValue({ link_id: "L1", authorize_url: AUTH });
    relayGet.mockResolvedValueOnce({ state: "pending" }).mockResolvedValueOnce({ state: "linked", account_id: "acc-1" });
    vi.spyOn(window, "open").mockReturnValue({ location: { href: "" }, opener: null, close: vi.fn() } as unknown as Window);
    const onLinked = vi.fn();
    renderWithProviders(<FanvueConnectCard onLinked={onLinked} />);

    fireEvent.click(button());
    await tick(0);
    await tick(1500);
    await tick(1500);
    expect(onLinked).toHaveBeenCalledWith("acc-1");
    expect(relayGet).toHaveBeenCalledTimes(2);
    expect(relayGet).toHaveBeenCalledWith("/admin/fanvue/link/L1", undefined, expect.anything());
  }));

  it("an iOS return with a link id polls that link", () => withFakeTimers(async () => {
    relayGet.mockResolvedValue({ state: "linked", account_id: "acc-9" });
    const onLinked = vi.fn();
    renderWithProviders(<FanvueConnectCard onLinked={onLinked} resume={{ linkId: "L9" }} />);
    await tick(1500);
    expect(onLinked).toHaveBeenCalledWith("acc-9");
    expect(relayGet).toHaveBeenCalledWith("/admin/fanvue/link/L9", undefined, expect.anything());
  }));

  it("an expired link reads its error and can start again", () => withFakeTimers(async () => {
    relayGet.mockRejectedValue(new RelayError(404, { detail: "no such Fanvue link (expired?)" }));
    renderWithProviders(<FanvueConnectCard resume={{ linkId: "L9" }} />);
    await tick(1500);
    expect(screen.getByText("The Fanvue link expired. Try again.")).toBeInTheDocument();
    expect(button()).toBeEnabled();
  }));

  it("carries no AI statement or attestation", () => {
    renderWithProviders(<FanvueConnectCard />);
    expect(document.body.textContent).not.toMatch(/\bAI\b|attest/i);
  });
});
