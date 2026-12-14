import { onAccountSessionCaptured } from "@/lib/accountSession";
import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

vi.mock("@/lib/relay", async (orig) => {
  const real = await orig<typeof import("@/lib/relay")>();
  return { ...real, relay: { get: vi.fn(), post: vi.fn() } };
});

vi.mock("@/components/setup/remoteLogin", async (orig) => ({
  ...(await orig<typeof import("@/components/setup/remoteLogin")>()), RETRY_AFTER_MS: 30,
}));

import BrowserbaseLoginCard, { POLL_GIVE_UP_MS, type RemoteLoginStatus } from "@/components/setup/BrowserbaseLoginCard";
import { relay, RelayError } from "@/lib/relay";
import * as cellFlag from "@/lib/cellFlag";
import * as cellMap from "@/lib/cellMap";
import * as platform from "@/lib/platform";
const relayGet = relay.get as unknown as Mock;
const relayPost = relay.post as unknown as Mock;

let client: QueryClient;
function wrapper({ children }: { children: ReactNode }) {
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

const job = (over: Partial<RemoteLoginStatus>): RemoteLoginStatus => ({
  id: "job1", backend: "browserbase", state: "starting", message: "", error: null, account_id: null,
  session_file: null, proxy: "custom", proxy_label: "isp-1", live_view_url: null,
  expires_at: 0, ...over,
});

let current: RemoteLoginStatus;
beforeEach(() => {
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  relayGet.mockReset();
  relayPost.mockReset();
  relayGet.mockImplementation((path: string) =>
    Promise.resolve(path === "/admin/proxies"
      ? { proxies: [{ label: "isp-1", scheme: "http", host: "203.0.113.9", port: 12323 }], pool: { size: 3, account_ids: [] } }
      : current));
  relayPost.mockImplementation(() => Promise.resolve(job({})));
});
afterEach(() => cleanup());

function start(onLinked = vi.fn(), keepProxy = false) {
  render(<BrowserbaseLoginCard onLinked={onLinked} keepProxy={keepProxy} />, { wrapper });
  fireEvent.change(screen.getByLabelText("OnlyFans email"), { target: { value: "a@b.c" } });
  fireEvent.change(screen.getByLabelText("OnlyFans password"), { target: { value: "pw" } });
  fireEvent.click(screen.getByRole("button", { name: "Start browser login" }));
  return onLinked;
}

describe("BrowserbaseLoginCard", () => {
  it("says the proxy is automatic and can be changed later", () => {
    render(<BrowserbaseLoginCard />, { wrapper });
    expect(screen.getByText(/^Proxy assigned automatically \(an account already on one keeps it\)\. You can add yours after linking\.$/)).toBeInTheDocument();
    expect(screen.queryByRole("combobox")).toBeNull();
    expect(screen.queryByRole("button", { name: "How it works" })).toBeNull();
    expect(screen.queryByText(/Proxy for this account/)).toBeNull();
  });

  it("a re-link says the account keeps its proxy", () => {
    render(<BrowserbaseLoginCard keepProxy />, { wrapper });
    expect(screen.getByText(/^Keeps its current proxy\./)).toBeInTheDocument();
  });

  it("a new login's start leaves the proxy to the relay; a re-link sends none", async () => {
    start();
    await waitFor(() => expect(relayPost).toHaveBeenCalledWith("/admin/login/remote/start", {
      email: "a@b.c", password: "pw", backend: "browserbase", proxy: undefined, nickname: undefined,
    }, { cellAccountId: undefined }));
    cleanup();
    relayPost.mockClear();
    start(vi.fn(), true);
    await waitFor(() => expect(relayPost).toHaveBeenCalledWith("/admin/login/remote/start", expect.objectContaining({ proxy: "none" }), { cellAccountId: undefined }));
  });

  it("a re-link names its Creator to the front door on start, poll, 2FA and stop, and pins no OnlyFans account", async () => {
    current = job({ state: "otp", message: "OnlyFans asks for the 2FA code" });
    render(<BrowserbaseLoginCard cellAccountId="of-7" />, { wrapper });
    fireEvent.change(screen.getByLabelText("OnlyFans email"), { target: { value: "a@b.c" } });
    fireEvent.change(screen.getByLabelText("OnlyFans password"), { target: { value: "pw" } });
    fireEvent.click(screen.getByRole("button", { name: "Start browser login" }));
    const cell = { cellAccountId: "of-7" };
    await waitFor(() => expect(relayPost).toHaveBeenCalledWith("/admin/login/remote/start",
      expect.not.objectContaining({ expected_account_id: expect.anything() }), cell));
    await waitFor(() => expect(relayGet).toHaveBeenCalledWith("/admin/login/remote/job1", cell));
    fireEvent.change(await screen.findByLabelText("2FA code"), { target: { value: "123456" } });
    fireEvent.click(screen.getByRole("button", { name: "Submit code" }));
    await waitFor(() => expect(relayPost).toHaveBeenLastCalledWith("/admin/login/remote/job1/otp", { code: "123456" }, cell));
    fireEvent.click(screen.getByRole("button", { name: "Stop login" }));
    expect(relayPost).toHaveBeenLastCalledWith("/admin/login/remote/job1/cancel", undefined, cell);
  });

  it("a Creator taken from another Agency signs in again on its own Cell, is switched on, then links", async () => {
    vi.spyOn(cellFlag, "cellMode").mockReturnValue(true);
    vi.spyOn(cellMap, "refreshCellMap").mockResolvedValue({ accounts: [], cells: [], generation: 1 } as never);
    try {
      const jobs: Record<string, RemoteLoginStatus> = {
        "/admin/login/remote/job1": job({ state: "error", error: "CreatorMoved: now yours", moved_account_id: "777" }),
        "/admin/login/remote/job2": job({ id: "job2", state: "done", account_id: "777" }),
      };
      relayGet.mockImplementation((path: string) => Promise.resolve(jobs[path]));
      relayPost.mockResolvedValueOnce(job({})).mockResolvedValueOnce(job({ id: "job2" }));
      const onLinked = start();
      await waitFor(() => expect(onLinked).toHaveBeenCalledWith("777"), { timeout: 4000 });
      const starts = relayPost.mock.calls.filter(([p]) => p === "/admin/login/remote/start");
      expect(starts).toHaveLength(2);
      expect(starts[1]).toEqual(["/admin/login/remote/start",
        expect.objectContaining({ password: "pw", expected_account_id: "777" }), { cellAccountId: "777" }]);
      expect(relayGet).toHaveBeenCalledWith("/admin/login/remote/job2", { cellAccountId: "777" });
      expect(relayPost).toHaveBeenCalledWith("/admin/accounts/777/active", { active: true }, { cellAccountId: "777" });
      expect(screen.queryByText(/Login failed/)).toBeNull();
    } finally { vi.restoreAllMocks(); }
  });

  it("a transient second-start failure keeps the moved target so Try again goes straight to the Creator's Cell", async () => {
    vi.spyOn(cellFlag, "cellMode").mockReturnValue(true);
    vi.spyOn(cellMap, "refreshCellMap").mockResolvedValue({ accounts: [], cells: [], generation: 1 } as never);
    try {
      const jobs: Record<string, RemoteLoginStatus> = {
        "/admin/login/remote/job1": job({ state: "error", error: "CreatorMoved: now yours", moved_account_id: "777" }),
        "/admin/login/remote/job2": job({ id: "job2", state: "done", account_id: "777" }),
      };
      relayGet.mockImplementation((path: string) => Promise.resolve(jobs[path]));
      relayPost
        .mockResolvedValueOnce(job({}))
        .mockRejectedValueOnce(new RelayError(403, {}, "not your account"))
        .mockResolvedValueOnce(job({ id: "job2" }))
        .mockResolvedValueOnce({ ok: true });
      const onLinked = start();
      expect(await screen.findByRole("alert")).toHaveTextContent("Couldn't start the login: not your account");
      expect(screen.queryByText(/Login failed: CreatorMoved/)).toBeNull();
      fireEvent.change(screen.getByLabelText("OnlyFans password"), { target: { value: "pw" } });
      fireEvent.click(screen.getByRole("button", { name: "Try again" }));
      await waitFor(() => expect(onLinked).toHaveBeenCalledWith("777"), { timeout: 4000 });
      const starts = relayPost.mock.calls.filter(([p]) => p === "/admin/login/remote/start");
      expect(starts).toHaveLength(3);
      expect(starts[2]).toEqual(["/admin/login/remote/start",
        expect.objectContaining({ password: "pw", expected_account_id: "777" }), { cellAccountId: "777" }]);
    } finally { vi.restoreAllMocks(); }
  });

  it("a failed activation after takeover reports the error and retries activation without another login", async () => {
    vi.spyOn(cellFlag, "cellMode").mockReturnValue(true);
    vi.spyOn(cellMap, "refreshCellMap").mockResolvedValue({ accounts: [], cells: [], generation: 1 } as never);
    try {
      const jobs: Record<string, RemoteLoginStatus> = {
        "/admin/login/remote/job1": job({ state: "error", error: "CreatorMoved: now yours", moved_account_id: "777" }),
        "/admin/login/remote/job2": job({ id: "job2", state: "done", account_id: "777" }),
      };
      relayGet.mockImplementation((path: string) => Promise.resolve(jobs[path]));
      relayPost
        .mockResolvedValueOnce(job({}))
        .mockResolvedValueOnce(job({ id: "job2" }))
        .mockRejectedValueOnce(new RelayError(503, {}, "cell busy"))
        .mockResolvedValueOnce({ ok: true });
      const onLinked = start();
      expect(await screen.findByRole("alert")).toHaveTextContent("couldn't be switched on (cell busy)");
      expect(onLinked).not.toHaveBeenCalled();
      expect(screen.queryByText(/Account 777 added/)).toBeNull();
      fireEvent.click(screen.getByRole("button", { name: "Switch on creator" }));
      await waitFor(() => expect(onLinked).toHaveBeenCalledWith("777"));
      expect(screen.getByText(/Account 777 added/)).toBeInTheDocument();
      expect(relayPost.mock.calls.filter(([p]) => p === "/admin/login/remote/start")).toHaveLength(2);
      expect(relayPost.mock.calls.filter(([p]) => p === "/admin/accounts/777/active")).toHaveLength(2);
    } finally { vi.restoreAllMocks(); }
  });

  it("an unsynced takeover waits for Try again with password prompt and sends that retry straight to the Creator's Cell", async () => {
    vi.spyOn(cellFlag, "cellMode").mockReturnValue(true);
    vi.spyOn(cellMap, "refreshCellMap").mockResolvedValue({ accounts: [], cells: [], generation: 1 } as never);
    try {
      const jobs: Record<string, RemoteLoginStatus> = {
        "/admin/login/remote/job1": job({ state: "error", error: "CreatorMoved: syncing", moved_account_id: "777", moved_ready: false }),
        "/admin/login/remote/job2": job({ id: "job2", state: "done", account_id: "777" }),
      };
      relayGet.mockImplementation((path: string) => Promise.resolve(jobs[path]));
      relayPost
        .mockResolvedValueOnce(job({}))
        .mockResolvedValueOnce(job({ id: "job2" }))
        .mockResolvedValueOnce({ ok: true });
      const onLinked = start();
      const alert = await screen.findByRole("alert");
      expect(alert).toHaveTextContent("still updating access");
      expect(alert).toHaveTextContent("enter the password again");
      expect(alert.textContent).not.toContain("Couldn't start the login");
      expect(relayPost.mock.calls.filter(([p]) => p === "/admin/login/remote/start")).toHaveLength(1);
      fireEvent.change(screen.getByLabelText("OnlyFans password"), { target: { value: "pw" } });
      fireEvent.click(screen.getByRole("button", { name: "Try again" }));
      await waitFor(() => expect(onLinked).toHaveBeenCalledWith("777"), { timeout: 4000 });
      const starts = relayPost.mock.calls.filter(([p]) => p === "/admin/login/remote/start");
      expect(starts).toHaveLength(2);
      expect(starts[1]).toEqual(["/admin/login/remote/start",
        expect.objectContaining({ password: "pw", expected_account_id: "777" }), { cellAccountId: "777" }]);
    } finally { vi.restoreAllMocks(); }
  });

  it("an ordinary failed login does not sign in again", async () => {
    current = job({ state: "error", error: "wrong password" });
    start();
    expect(await screen.findByText(/Login failed: wrong password/)).toBeInTheDocument();
    expect(relayPost.mock.calls.filter(([p]) => p === "/admin/login/remote/start")).toHaveLength(1);
  });

  it("a slow or stuck login offers one button that fills again, then checks sign-in, on the Creator's Cell", async () => {
    current = job({ state: "typing", message: "waiting for OnlyFans" });
    render(<BrowserbaseLoginCard cellAccountId="of-7" />, { wrapper });
    fireEvent.change(screen.getByLabelText("OnlyFans email"), { target: { value: "a@b.c" } });
    fireEvent.change(screen.getByLabelText("OnlyFans password"), { target: { value: "pw" } });
    fireEvent.click(screen.getByRole("button", { name: "Start browser login" }));
    await screen.findByRole("button", { name: "Stop login" });
    expect(screen.queryByRole("button", { name: "Fill login again" })).toBeNull();
    relayPost.mockImplementation(() => Promise.resolve(job({ state: "typing", message: "filling the OnlyFans login again" })));
    fireEvent.click(await screen.findByRole("button", { name: "Fill login again" }));
    await waitFor(() => expect(relayPost).toHaveBeenLastCalledWith("/admin/login/remote/job1/retry", { mode: "fill" }, { cellAccountId: "of-7" }));
    current = job({ state: "typing", message: "filling the OnlyFans login again" });
    relayPost.mockImplementation(() => Promise.reject(new RelayError(409, {}, "nothing to fill or check right now (state: otp)")));
    fireEvent.click(await screen.findByRole("button", { name: "Fill login again" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("nothing to fill or check right now");
    current = job({ state: "challenge", message: "human verification required" });
    const checkBtn = await screen.findByRole("button", { name: "Check if signed in" }, { timeout: 4000 });
    expect(checkBtn).toBeInTheDocument();
    expect(screen.queryByText(/nothing to fill or check/)).toBeNull();
    expect(screen.queryByRole("button", { name: "Fill login again" })).toBeNull();
    relayPost.mockImplementation(() => Promise.resolve(job({ state: "challenge", message: "human verification required" })));
    fireEvent.click(checkBtn);
    await waitFor(() => expect(relayPost).toHaveBeenLastCalledWith("/admin/login/remote/job1/retry", { mode: "check" }, { cellAccountId: "of-7" }));
    current = job({ state: "otp", message: "OnlyFans asks for the 2FA code" });
    await screen.findByLabelText("2FA code", undefined, { timeout: 4000 });
    expect(screen.queryByRole("button", { name: "Check if signed in" })).toBeNull();
  }, 15_000);

  it("Start browser login is enabled once email and password are in", () => {
    render(<BrowserbaseLoginCard />, { wrapper });
    const go = screen.getByRole("button", { name: "Start browser login" });
    expect(go).toBeDisabled();
    fireEvent.change(screen.getByLabelText("OnlyFans email"), { target: { value: "a@b.c" } });
    fireEvent.change(screen.getByLabelText("OnlyFans password"), { target: { value: "pw" } });
    expect(go).toBeEnabled();
  });

  it("an inactive card (the Extension shown) draws no Start button", () => {
    render(<BrowserbaseLoginCard active={false} />, { wrapper });
    expect(screen.queryByRole("button", { name: "Start browser login" })).toBeNull();
  });

  it("names the Inflowwww proxy on success", async () => {
    current = job({ state: "done", account_id: "778", proxy: "infloww", proxy_label: "" });
    start();
    expect(await screen.findByText("Account 778 added. The Inflowwww proxy is attached for all later traffic.")).toBeInTheDocument();
  });

  it("signals capture once per completed login, not on ordinary status refresh", async () => {
    const captured = vi.fn();
    const other = vi.fn();
    const stop = onAccountSessionCaptured("777", captured);
    const stopOther = onAccountSessionCaptured("778", other);
    try {
      current = job({ state: "done", account_id: "777" });
      start();
      await waitFor(() => expect(captured).toHaveBeenCalledTimes(1));
      await act(async () => { await client.refetchQueries({ queryKey: ["remote-login", "job1"] }); });
      expect(captured).toHaveBeenCalledTimes(1);
      expect(other).not.toHaveBeenCalled();
    } finally { stop(); stopOther(); }
  });

  it("names the attached proxy and hands the account on at once", async () => {
    current = job({ state: "done", account_id: "777" });
    const onLinked = start();
    await waitFor(() => expect(onLinked).toHaveBeenCalledWith("777"));
    expect(screen.getByText("Account 777 added. Proxy isp-1 is attached for all later traffic.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Continue" })).toBeNull();
  });

  it("replaces the form with progress, the live view and Stop login while the job runs", async () => {
    current = job({ state: "challenge", live_view_url: "https://www.browserbase.com/devtools-fullscreen/x" });
    start();
    expect(await screen.findByText("OnlyFans is showing a verification check. Solve it in the live view.")).toBeInTheDocument();
    expect(screen.getByTitle("Browserbase live view")).toHaveAttribute("src", current.live_view_url);
    const full = screen.getByRole("link", { name: /Open live view full screen/ });
    expect(full).toHaveAttribute("href", current.live_view_url);
    expect(full).toHaveAttribute("target", "_blank");
    expect(screen.queryByLabelText("OnlyFans password")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Stop login" }));
    expect(relayPost).toHaveBeenLastCalledWith("/admin/login/remote/job1/cancel", undefined, { cellAccountId: undefined });
  });

  it("asks for the 2FA code on the card, keeps the live view, and posts the code to the job's otp route", async () => {
    current = job({ state: "otp", message: "OnlyFans asks for the 2FA code", live_view_url: "https://www.browserbase.com/devtools-fullscreen/x" });
    start();
    expect(await screen.findByText("OnlyFans is asking for the 2FA code. Enter it within about 4 minutes, below or in the live view.")).toBeInTheDocument();
    const field = screen.getByLabelText("2FA code");
    expect(field).toHaveFocus();
    expect(field).toHaveAttribute("inputmode", "numeric");
    expect(screen.getByTitle("Browserbase live view")).toHaveAttribute("src", current.live_view_url);
    const submit = screen.getByRole("button", { name: "Submit code" });
    fireEvent.change(field, { target: { value: "12 3a" } });
    expect(field).toHaveValue("123a");
    expect(submit).toBeDisabled();
    fireEvent.change(field, { target: { value: "123456" } });
    relayPost.mockImplementation(() => Promise.resolve(job({ state: "otp", message: "checking the 2FA code" })));
    fireEvent.click(submit);
    await waitFor(() => expect(relayPost).toHaveBeenLastCalledWith("/admin/login/remote/job1/otp", { code: "123456" }, { cellAccountId: undefined }));
    expect(await screen.findByText("Checking the code with OnlyFans…")).toBeInTheDocument();
    expect(screen.getByLabelText("2FA code")).toHaveValue("");
  });

  it("shows a rejected code and a refused POST as errors, and takes another code", async () => {
    current = job({ state: "otp", message: "OnlyFans didn't accept that code (or hasn't answered yet) — try again", live_view_url: "https://www.browserbase.com/devtools-fullscreen/x" });
    start();
    expect(await screen.findByRole("alert")).toHaveTextContent("OnlyFans didn't accept that code (or hasn't answered yet). Check it and try again.");
    const field = screen.getByLabelText("2FA code");
    fireEvent.change(field, { target: { value: "654321" } });
    relayPost.mockImplementation(() => Promise.reject(new RelayError(409, {}, "the login is not waiting for a 2FA code (state: typing)")));
    fireEvent.click(screen.getByRole("button", { name: "Submit code" }));
    await waitFor(() => expect(relayPost).toHaveBeenLastCalledWith("/admin/login/remote/job1/otp", { code: "654321" }, { cellAccountId: undefined }));
    expect(await screen.findByText("Couldn't send the code: the login is not waiting for a 2FA code (state: typing)")).toBeInTheDocument();
    expect(screen.getByLabelText("2FA code")).toHaveValue("654321");
    expect(screen.getByRole("button", { name: "Submit code" })).toBeEnabled();
  });

  it("locks the field while the code is in flight", async () => {
    current = job({ state: "otp", message: "OnlyFans asks for the 2FA code", live_view_url: "https://www.browserbase.com/devtools-fullscreen/x" });
    start();
    const field = await screen.findByLabelText("2FA code");
    fireEvent.change(field, { target: { value: "123456" } });
    let answer: (j: RemoteLoginStatus) => void = () => {};
    relayPost.mockImplementation(() => new Promise<RemoteLoginStatus>((ok) => { answer = ok; }));
    fireEvent.click(screen.getByRole("button", { name: "Submit code" }));
    expect(await screen.findByRole("button", { name: "Sending…" })).toBeDisabled();
    expect(field).toBeDisabled();
    fireEvent.submit(field.closest("form")!);
    expect(relayPost.mock.calls.filter(([p]) => p === "/admin/login/remote/job1/otp")).toHaveLength(1);
    await act(async () => answer(job({ state: "otp", message: "checking the 2FA code" })));
    expect(await screen.findByText("Checking the code with OnlyFans…")).toBeInTheDocument();
    expect(screen.getByLabelText("2FA code")).toBeDisabled();
    expect(screen.getByLabelText("2FA code")).toHaveValue("");
    current = job({ state: "otp", message: "OnlyFans didn't accept that code (or hasn't answered yet) — try again", live_view_url: "https://www.browserbase.com/devtools-fullscreen/x" });
    await act(async () => { await client.refetchQueries({ queryKey: ["remote-login", "job1"] }); });
    await waitFor(() => expect(screen.getByLabelText("2FA code")).toBeEnabled());
  });

  it("keeps the field locked when a poll read before the code was in lands after the POST", async () => {
    current = job({ state: "otp", message: "OnlyFans asks for the 2FA code — enter it here or in the live view", live_view_url: "https://www.browserbase.com/devtools-fullscreen/x" });
    start();
    const field = await screen.findByLabelText("2FA code");
    let stale: (j: RemoteLoginStatus) => void = () => {};
    const ask = current;
    relayGet.mockImplementation((path: string) => path === "/admin/proxies"
      ? Promise.resolve({ proxies: [], pool: { size: 0, account_ids: [] } })
      : new Promise<RemoteLoginStatus>((ok) => { stale = ok; }));
    void client.refetchQueries({ queryKey: ["remote-login", "job1"] });
    fireEvent.change(field, { target: { value: "123456" } });
    relayPost.mockImplementation(() => Promise.resolve(job({ state: "otp", message: "checking the 2FA code", live_view_url: ask.live_view_url })));
    fireEvent.click(screen.getByRole("button", { name: "Submit code" }));
    expect(await screen.findByText("Checking the code with OnlyFans…")).toBeInTheDocument();
    await act(async () => {
      stale(ask);
      await new Promise((r) => setTimeout(r, 50));
    });
    expect(screen.getByText("Checking the code with OnlyFans…")).toBeInTheDocument();
    expect(screen.getByLabelText("2FA code")).toBeDisabled();
    expect(screen.getByRole("button", { name: "Submit code" })).toBeDisabled();
  });

  it("keeps a newer poll that is already past the prompt when the POST answers later", async () => {
    current = job({ state: "otp", message: "OnlyFans asks for the 2FA code", live_view_url: "https://www.browserbase.com/devtools-fullscreen/x" });
    start();
    const field = await screen.findByLabelText("2FA code");
    let answer: (j: RemoteLoginStatus) => void = () => {};
    relayPost.mockImplementation(() => new Promise<RemoteLoginStatus>((ok) => { answer = ok; }));
    fireEvent.change(field, { target: { value: "123456" } });
    fireEvent.click(screen.getByRole("button", { name: "Submit code" }));
    await waitFor(() => expect(relayPost).toHaveBeenCalled());
    current = job({ state: "typing", message: "waiting for OnlyFans", live_view_url: "https://www.browserbase.com/devtools-fullscreen/x" });
    await act(async () => { await client.refetchQueries({ queryKey: ["remote-login", "job1"] }); });
    await waitFor(() => expect(screen.queryByLabelText("2FA code")).not.toBeInTheDocument());
    await act(async () => {
      answer(job({ state: "otp", message: "checking the 2FA code", live_view_url: "https://www.browserbase.com/devtools-fullscreen/x" }));
      await new Promise((r) => setTimeout(r, 50));
    });
    expect(screen.queryByLabelText("2FA code")).not.toBeInTheDocument();
    expect(client.getQueryData<RemoteLoginStatus>(["remote-login", "job1"])?.state).toBe("typing");
  });

  it("takes a pasted 1234-5678 as the 8-digit code, and leaves anything else visibly wrong", async () => {
    current = job({ state: "otp", message: "OnlyFans asks for the 2FA code", live_view_url: "https://www.browserbase.com/devtools-fullscreen/x" });
    start();
    const field = await screen.findByLabelText("2FA code");
    const user = userEvent.setup();
    await user.click(field);
    await user.paste("1234-5678");
    expect(field).toHaveValue("12345678");
    const submit = screen.getByRole("button", { name: "Submit code" });
    expect(submit).toBeEnabled();
    await user.clear(field);
    await user.paste(" 123 456 ");
    expect(field).toHaveValue("123456");
    for (const typed of ["12a3456", "123456789", "123.456"]) {
      await user.clear(field);
      await user.type(field, typed);
      expect(field).toHaveValue(typed);
      expect(submit).toBeDisabled();
    }
    await user.clear(field);
    await user.paste("1234-5678");
    relayPost.mockImplementation(() => Promise.resolve(job({ state: "otp", message: "checking the 2FA code" })));
    await user.click(submit);
    await waitFor(() => expect(relayPost).toHaveBeenLastCalledWith("/admin/login/remote/job1/otp", { code: "12345678" }, { cellAccountId: undefined }));
  });

  it("says when the relay couldn't type the code", async () => {
    current = job({ state: "otp", message: "couldn't type the 2FA code — try again or type it in the live view", live_view_url: "https://www.browserbase.com/devtools-fullscreen/x" });
    start();
    expect(await screen.findByRole("alert")).toHaveTextContent("The code couldn't be typed into OnlyFans. Try again, or type it in the live view.");
    expect(screen.getByLabelText("2FA code")).toBeEnabled();
  });

  it("clears the typed code and its error when the job leaves the 2FA prompt", async () => {
    current = job({ state: "otp", message: "OnlyFans asks for the 2FA code", live_view_url: "https://www.browserbase.com/devtools-fullscreen/x" });
    start();
    const field = await screen.findByLabelText("2FA code");
    fireEvent.change(field, { target: { value: "654321" } });
    relayPost.mockImplementation(() => Promise.reject(new RelayError(409, {}, "a code is already being checked")));
    fireEvent.click(screen.getByRole("button", { name: "Submit code" }));
    expect(await screen.findByText("Couldn't send the code: a code is already being checked")).toBeInTheDocument();
    expect(screen.getByLabelText("2FA code")).toHaveValue("654321");
    current = job({ state: "typing", live_view_url: "https://www.browserbase.com/devtools-fullscreen/x" });
    await act(async () => { client.setQueryData(["remote-login", "job1"], current); });
    await waitFor(() => expect(screen.queryByLabelText("2FA code")).toBeNull());
    current = job({ state: "otp", message: "OnlyFans asks for the 2FA code", live_view_url: "https://www.browserbase.com/devtools-fullscreen/x" });
    await act(async () => { client.setQueryData(["remote-login", "job1"], current); });
    expect(await screen.findByLabelText("2FA code")).toHaveValue("");
    expect(screen.queryByText(/Couldn't send the code/)).toBeNull();
  });

  it("shows no code field outside the 2FA prompt", async () => {
    current = job({ state: "challenge", live_view_url: "https://www.browserbase.com/devtools-fullscreen/x" });
    start();
    await screen.findByText("OnlyFans is showing a verification check. Solve it in the live view.");
    expect(screen.queryByLabelText("2FA code")).toBeNull();
  });

  it("unmounting stops a running job and says it no longer runs", async () => {
    current = job({ state: "challenge" });
    const onBusy = vi.fn();
    const { unmount } = render(<BrowserbaseLoginCard onBusy={onBusy} />, { wrapper });
    fireEvent.change(screen.getByLabelText("OnlyFans email"), { target: { value: "a@b.c" } });
    fireEvent.change(screen.getByLabelText("OnlyFans password"), { target: { value: "pw" } });
    fireEvent.click(screen.getByRole("button", { name: "Start browser login" }));
    await waitFor(() => expect(onBusy).toHaveBeenLastCalledWith(true));
    unmount();
    expect(relayPost).toHaveBeenLastCalledWith("/admin/login/remote/job1/cancel", undefined, { cellAccountId: undefined });
    expect(onBusy).toHaveBeenLastCalledWith(false);
  });

  it("a start that answers after the unmount is stopped at once", async () => {
    let answer: (v: RemoteLoginStatus) => void = () => {};
    relayPost.mockImplementation((path: string) => path === "/admin/login/remote/start"
      ? new Promise((r) => { answer = r; }) : Promise.resolve(job({})));
    const { unmount } = render(<BrowserbaseLoginCard />, { wrapper });
    fireEvent.change(screen.getByLabelText("OnlyFans email"), { target: { value: "a@b.c" } });
    fireEvent.change(screen.getByLabelText("OnlyFans password"), { target: { value: "pw" } });
    fireEvent.click(screen.getByRole("button", { name: "Start browser login" }));
    await waitFor(() => expect(relayPost).toHaveBeenCalledWith("/admin/login/remote/start", expect.anything(), { cellAccountId: undefined }));
    unmount();
    await act(async () => { answer(job({ id: "late" })); });
    await waitFor(() => expect(relayPost).toHaveBeenLastCalledWith("/admin/login/remote/late/cancel", undefined, { cellAccountId: undefined }));
  });

  it("unmounting after the job finished cancels nothing", async () => {
    current = job({ state: "done", account_id: "777" });
    const onLinked = vi.fn();
    const { unmount } = render(<BrowserbaseLoginCard onLinked={onLinked} />, { wrapper });
    fireEvent.change(screen.getByLabelText("OnlyFans email"), { target: { value: "a@b.c" } });
    fireEvent.change(screen.getByLabelText("OnlyFans password"), { target: { value: "pw" } });
    fireEvent.click(screen.getByRole("button", { name: "Start browser login" }));
    await waitFor(() => expect(onLinked).toHaveBeenCalledWith("777"));
    unmount();
    expect(relayPost.mock.calls.map(([p]) => p)).not.toContain("/admin/login/remote/job1/cancel");
  });

  it("a job the relay lost (404) ends: polling stops and the form comes back", async () => {
    relayGet.mockImplementation(() => Promise.reject(new RelayError(404, { detail: "no such login job (expired?)" }, "relay 404")));
    start();
    expect(await screen.findByRole("alert")).toHaveTextContent("Login failed: the relay lost this login");
    expect(screen.getByLabelText("OnlyFans email")).toBeInTheDocument();
    const polls = relayGet.mock.calls.length;
    await act(async () => { await new Promise((r) => setTimeout(r, 1700)); });
    expect(relayGet.mock.calls.length).toBe(polls);
  });

  describe("status reads failing (not 404)", () => {
    const fail = () => relayGet.mockImplementation(() => Promise.reject(new RelayError(500, {}, "relay 500")));
    const tick = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });
    beforeEach(() => { vi.useFakeTimers(); });
    afterEach(() => { vi.useRealTimers(); });

    it("before the first status: progress, Stop login and the error, never a blank card; polling goes on", async () => {
      fail();
      start();
      await tick(8_000);
      expect(screen.getByRole("status")).toHaveTextContent("Waiting for the login's first status…");
      expect(screen.getByRole("button", { name: "Stop login" })).toBeInTheDocument();
      expect(screen.getByRole("alert")).toHaveTextContent("Couldn't read this login's status (relay 500). Still trying…");
      const polls = relayGet.mock.calls.length;
      await tick(3_000);
      expect(relayGet.mock.calls.length).toBeGreaterThan(polls);
    });

    it(`failing for ${POLL_GIVE_UP_MS / 1000} s straight stops the poll: Stop login and Try again; Try again polls again`, async () => {
      fail();
      start();
      await tick(POLL_GIVE_UP_MS + 20_000);
      expect(screen.getByRole("alert")).toHaveTextContent("so the card stopped checking");
      expect(screen.getByRole("button", { name: "Stop login" })).toBeInTheDocument();
      const polls = relayGet.mock.calls.length;
      await tick(10_000);
      expect(relayGet.mock.calls.length).toBe(polls);
      current = job({ state: "otp", message: "OnlyFans asks for the 2FA code" });
      relayGet.mockImplementation(() => Promise.resolve(current));
      fireEvent.click(screen.getByRole("button", { name: "Try again" }));
      await tick(100);
      expect(screen.getByRole("status")).toHaveTextContent("OnlyFans is asking for the 2FA code.");
      expect(screen.queryByRole("alert")).toBeNull();
    });

    it("Stop login after the poll gave up stops the job and reads the stop back", async () => {
      fail();
      start();
      await tick(POLL_GIVE_UP_MS + 20_000);
      current = job({ state: "cancelled" });
      relayGet.mockImplementation(() => Promise.resolve(current));
      fireEvent.click(screen.getByRole("button", { name: "Stop login" }));
      await tick(100);
      expect(relayPost).toHaveBeenCalledWith("/admin/login/remote/job1/cancel", undefined, { cellAccountId: undefined });
      expect(screen.getByText("Login cancelled.")).toBeInTheDocument();
      expect(screen.getByLabelText("OnlyFans email")).toBeInTheDocument();
    });
  });

  it("says a refused start couldn't start", async () => {
    relayPost.mockImplementation(() => Promise.reject(new RelayError(503, {}, "BROWSERBASE_API_KEY is not set")));
    start();
    expect(await screen.findByRole("alert")).toHaveTextContent("Couldn't start the login: BROWSERBASE_API_KEY is not set");
  });
});

describe("BrowserbaseLoginCard, Fansly", () => {
  function startFansly(onLinked = vi.fn()) {
    render(<BrowserbaseLoginCard platform="fansly" onLinked={onLinked} />, { wrapper });
    fireEvent.change(screen.getByLabelText("Fansly username or email"), { target: { value: "creator_name" } });
    fireEvent.change(screen.getByLabelText("Fansly password"), { target: { value: "pw" } });
    fireEvent.click(screen.getByRole("button", { name: "Start browser login" }));
    return onLinked;
  }

  it("names Fansly, takes a username, and sends the Platform", async () => {
    render(<BrowserbaseLoginCard platform="fansly" />, { wrapper });
    expect(screen.getByText("Fansly traffic after login uses the server IP.")).toBeInTheDocument();
    expect(screen.queryByLabelText("OnlyFans email")).toBeNull();
    expect(screen.getByLabelText("Fansly username or email")).toHaveAttribute("type", "text");
    cleanup();
    startFansly();
    await waitFor(() => expect(relayPost).toHaveBeenCalledWith("/admin/login/remote/start", {
      email: "creator_name", password: "pw", backend: "browserbase", platform: "fansly", proxy: undefined, nickname: undefined,
    }, { cellAccountId: undefined }));
  });

  it("an OnlyFans card sends no Platform", async () => {
    start();
    await waitFor(() => expect(relayPost).toHaveBeenCalledWith("/admin/login/remote/start", expect.anything(), { cellAccountId: undefined }));
    expect(relayPost.mock.calls[0][1]).not.toHaveProperty("platform", expect.anything());
  });

  it("reads Fansly through the states and the 2FA prompt", async () => {
    current = job({ state: "challenge", live_view_url: "https://www.browserbase.com/devtools-fullscreen/x" });
    startFansly();
    expect(await screen.findByText("Fansly is showing a verification check. Solve it in the live view.")).toBeInTheDocument();
    current = job({ state: "otp", message: "Fansly didn't accept that code (or hasn't answered yet) — try again", live_view_url: "https://www.browserbase.com/devtools-fullscreen/x" });
    await act(async () => { await client.refetchQueries({ queryKey: ["remote-login", "job1"] }); });
    expect(await screen.findByText("Fansly is asking for the 2FA code. Enter it within about 4 minutes, below or in the live view.")).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("Fansly didn't accept that code (or hasn't answered yet). Check it and try again.");
    fireEvent.change(screen.getByLabelText("2FA code"), { target: { value: "123456" } });
    relayPost.mockImplementation(() => Promise.resolve(job({ state: "otp", message: "checking the 2FA code" })));
    fireEvent.click(screen.getByRole("button", { name: "Submit code" }));
    expect(await screen.findByText("Checking the code with Fansly…")).toBeInTheDocument();
  });

  it("hands the Fansly account on once done", async () => {
    current = job({ state: "done", account_id: "900539700124344320", proxy: "none", proxy_label: "" });
    const onLinked = startFansly();
    expect(await screen.findByText("Account 900539700124344320 added. Later traffic uses the server IP.")).toBeInTheDocument();
    await waitFor(() => expect(onLinked).toHaveBeenCalledWith("900539700124344320"));
  });
});

describe("BrowserbaseLoginCard reads the Platform row", () => {
  const flip = (key: "onlyfans" | "fansly") => {
    const lookup = platform.platformRow;
    const row = lookup(key);
    vi.spyOn(platform, "platformRow").mockImplementation((p) =>
      p === key ? ({ ...row, bindsProxy: !row.bindsProxy } as platform.PlatformRow) : lookup(p));
  };
  afterEach(() => { vi.restoreAllMocks(); });

  it("an OnlyFans row that binds no proxy says the server IP, before and after the login", async () => {
    flip("onlyfans");
    current = job({ state: "done", account_id: "778", proxy: "infloww", proxy_label: "" });
    render(<BrowserbaseLoginCard />, { wrapper });
    expect(screen.getByText("OnlyFans traffic after login uses the server IP.")).toBeInTheDocument();
    cleanup();
    start();
    expect(await screen.findByText("Account 778 added. Later traffic uses the server IP.")).toBeInTheDocument();
  });

  it("a Fansly row that binds a proxy says the proxy is automatic and names it once linked", async () => {
    flip("fansly");
    current = job({ state: "done", account_id: "950", proxy: "custom", proxy_label: "isp-1" });
    render(<BrowserbaseLoginCard platform="fansly" />, { wrapper });
    expect(screen.getByText(/^Proxy assigned automatically/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Fansly username or email"), { target: { value: "creator_name" } });
    fireEvent.change(screen.getByLabelText("Fansly password"), { target: { value: "pw" } });
    fireEvent.click(screen.getByRole("button", { name: "Start browser login" }));
    expect(await screen.findByText("Account 950 added. Proxy isp-1 is attached for all later traffic.")).toBeInTheDocument();
  });

  it("an unregistered key shows Unknown platform with no login form and starts nothing", () => {
    render(<BrowserbaseLoginCard platform="unknown" />, { wrapper });
    expect(screen.getByText("Unknown platform")).toBeInTheDocument();
    expect(screen.queryByRole("textbox")).toBeNull();
    expect(screen.queryByRole("button")).toBeNull();
    expect(relayPost).not.toHaveBeenCalled();
  });
});
