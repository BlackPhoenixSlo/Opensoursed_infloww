import { Profiler } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, focusManager } from "@tanstack/react-query";
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";

import { jsonRes, renderWithProviders } from "@/test-utils";

let session: { user: { user_id: string; username: string } | null; chatter: { username: string } | null };
vi.mock("@/contexts/UserContext", () => ({ useUser: () => ({ user: session.user, loading: false }) }));
vi.mock("@/contexts/ChatterContext", () => ({ useChatter: () => ({ chatter: session.chatter }) }));

import ClockButton from "@/components/shifts/ClockButton";
import { ClockHeartbeat, useClockHeartbeat } from "@/components/shifts/ClockHeartbeat";
import { onNotice } from "@/lib/notices";
import { CLOCK_STATUS_KEY } from "@/lib/shifts";

const open = (id: number, in_utc = "2026-10-14T16:00:00Z") => ({
  clock_event_id: id, employee_id: 41, account_id: null, shift_id: null, in_utc, out_utc: null, close_reason: null,
});
type Status = {
  can_clock: boolean; reason: string | null; open: ReturnType<typeof open> | null;
  last_closed: { clock_event_id: number; out_utc: string; close_reason: string } | null;
  auto_clock_out_minutes: number; server_now: string;
};
const idle = (): Status => ({
  can_clock: true, reason: null, open: null, last_closed: null, auto_clock_out_minutes: 10,
  server_now: "2026-10-14T17:05:00Z",
});

let status: Status;
let clockInRefusal: { status: number; detail: unknown } | null;
let fetchMock: ReturnType<typeof vi.fn>;
let notices: string[];
let unsubscribe: () => void;

const posts = () => fetchMock.mock.calls
  .filter(([, init]) => init?.method === "POST")
  .map(([url, init]) => ({ path: String(url), body: init?.body ? JSON.parse(String(init.body)) : undefined }));

beforeEach(() => {
  session = { user: null, chatter: { username: "chatter_one" } };
  status = idle();
  clockInRefusal = null;
  notices = [];
  unsubscribe = onNotice((n) => notices.push(n.text));
  fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    if (method === "GET" && url === "/admin/shifts/clock-status") return jsonRes(status);
    if (method === "POST" && url === "/admin/shifts/clock-heartbeat") return jsonRes(status);
    if (method === "POST" && url === "/admin/shifts/clock-in") {
      if (clockInRefusal) return jsonRes({ detail: clockInRefusal.detail }, clockInRefusal.status);
      status = { ...status, open: open(7) };
      return jsonRes(status.open);
    }
    if (method === "POST" && url === "/admin/shifts/clock-out") {
      const closed = { ...status.open, out_utc: "2026-10-14T17:05:00Z", close_reason: "manual" };
      status = { ...status, open: null };
      return jsonRes(closed);
    }
    if (method === "GET" && url === "/admin/shifts/me") {
      return jsonRes({
        accounts: [{ account_id: "1000001", display_name: "creator_one", time_tracking_enabled: true,
          clock_in_reminder: false }],
        occurrences: [], open_clocks: [], reminder: null,
      });
    }
    return jsonRes({ detail: "unmocked" }, 404);
  });
  vi.stubGlobal("fetch", fetchMock);
});
afterEach(() => {
  unsubscribe();
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

const topButton = () => screen.findByRole("button", { name: /^Clock (in|out)/ });

describe("ClockButton", () => {
  it.each([
    ["the role is not enabled", { can_clock: false, reason: "role_not_enabled" }],
    ["time tracking is off", { can_clock: false, reason: "time_tracking_off" }],
  ])("renders nothing while %s and no event is open", async (_name, gate) => {
    status = { ...idle(), ...gate };
    const { container } = renderWithProviders(<ClockButton />);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith("/admin/shifts/clock-status", expect.anything()));
    await act(async () => { await new Promise((r) => setTimeout(r, 20)); });
    expect(container).toBeEmptyDOMElement();
  });

  it("reads nothing and renders nothing with no session", async () => {
    session = { user: null, chatter: null };
    const { container } = renderWithProviders(<ClockButton />);
    await act(async () => { await new Promise((r) => setTimeout(r, 20)); });
    expect(container).toBeEmptyDOMElement();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("an owner session reads the status too and shows Clock in when its role is ticked", async () => {
    session = { user: { user_id: "owner-1", username: "owner" }, chatter: null };
    renderWithProviders(<ClockButton />);
    expect(await topButton()).toHaveTextContent("Clock in");
  });

  it("asks \"Confirm clock in?\"; Cancel sends nothing; Yes clocks in agency-wide and says so", async () => {
    renderWithProviders(<ClockButton />);
    fireEvent.click(await topButton());
    const dialog = await screen.findByRole("dialog", { name: "Confirm clock in?" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(posts()).toEqual([]);

    fireEvent.click(await topButton());
    fireEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Yes" }));
    await waitFor(() => expect(notices).toEqual(["Clock in successful"]));
    expect(posts()).toEqual([{ path: "/admin/shifts/clock-in", body: {} }]);
    expect(await screen.findByRole("button", { name: /^Clock out/ })).toBeInTheDocument();
  });

  it("clocked in, shows Clock out with the elapsed time, and Confirm clock out? closes that event", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2026-10-14T17:05:00Z"));
    status = { ...idle(), open: open(7) };
    renderWithProviders(<ClockButton />);
    const button = await screen.findByRole("button", { name: /^Clock out/ });
    expect(within(button).getByText("1 h 5 min")).toBeInTheDocument();
    fireEvent.click(button);
    const dialog = await screen.findByRole("dialog", { name: "Confirm clock out?" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Yes" }));
    await waitFor(() => expect(notices).toEqual(["Clock out successful"]));
    expect(posts()).toEqual([{ path: "/admin/shifts/clock-out", body: { clock_event_id: 7 } }]);
  });

  it("in, out, in again says Clock in successful twice, as two toasts the toaster won't fold into one", async () => {
    const ids: string[] = [];
    const stop = onNotice((n) => ids.push(n.id));
    renderWithProviders(<ClockButton />);
    for (const [label, said] of [["Clock in", 1], ["Clock out", 2], ["Clock in", 3]] as const) {
      fireEvent.click(await screen.findByRole("button", { name: new RegExp(`^${label}`) }));
      fireEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Yes" }));
      await waitFor(() => expect(notices).toHaveLength(said));
    }
    stop();
    expect(notices).toEqual(["Clock in successful", "Clock out successful", "Clock in successful"]);
    expect(new Set(ids).size).toBe(3);
  });

  it("an open event shows Clock out even when the role was unticked since", async () => {
    status = { ...idle(), can_clock: false, reason: "role_not_enabled", open: open(8) };
    renderWithProviders(<ClockButton />);
    expect(await screen.findByRole("button", { name: /^Clock out/ })).toBeInTheDocument();
  });

  it("a 409 on clock-in says Infloww's \"You are already clocked in\"; a typed refusal keeps the Relay's message", async () => {
    clockInRefusal = { status: 409, detail: "already clocked in (event 3)" };
    renderWithProviders(<ClockButton />);
    fireEvent.click(await topButton());
    fireEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Yes" }));
    await waitFor(() => expect(notices).toEqual(["You are already clocked in"]));

    clockInRefusal = { status: 409, detail: { error: "time_tracking_off", message: "time tracking is off" } };
    fireEvent.click(await topButton());
    fireEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Yes" }));
    await waitFor(() => expect(notices).toEqual(["You are already clocked in", "time tracking is off"]));
  });

  it("a chatter in two Agencies opens the clock dialog to name a Creator, with no confirm", async () => {
    status = { ...idle(), reason: "pick_creator" };
    renderWithProviders(<ClockButton />);
    fireEvent.click(await topButton());
    expect(await screen.findByRole("dialog", { name: "Clock in and out" })).toBeInTheDocument();
    expect(screen.queryByRole("dialog", { name: "Confirm clock in?" })).toBeNull();
    expect(posts()).toEqual([]);
  });

  it("says \"You have been clocked out due to inactivity\" once when an event it saw open comes back auto-closed", async () => {
    status = { ...idle(), open: open(21) };
    const { queryClient } = renderWithProviders(<ClockButton />);
    await screen.findByRole("button", { name: /^Clock out/ });
    status = { ...idle(), last_closed: { clock_event_id: 21, out_utc: "2026-10-14T17:00:00Z", close_reason: "auto" } };
    await act(async () => { await queryClient.refetchQueries({ queryKey: CLOCK_STATUS_KEY }); });
    await waitFor(() => expect(notices).toEqual(["You have been clocked out due to inactivity"]));
    await act(async () => { await queryClient.refetchQueries({ queryKey: CLOCK_STATUS_KEY }); });
    expect(notices).toEqual(["You have been clocked out due to inactivity"]);
    expect(await screen.findByRole("button", { name: /^Clock in/ })).toBeInTheDocument();
  });

  describe("the lost connection (fake timers)", () => {
    const closedAuto = (id: number, out_utc = "2026-10-14T17:00:00Z"): Status => ({
      ...idle(), last_closed: { clock_event_id: id, out_utc, close_reason: "auto" },
    });

    it("a heartbeat that fails at the network level, then the event auto-closed, says the connection was lost, once", async () => {
      vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"], shouldAdvanceTime: true });
      status = { ...idle(), open: open(7) };
      const { queryClient } = renderWithProviders(<ClockButton />);
      await screen.findByRole("button", { name: /^Clock out/ });
      const answer = fetchMock.getMockImplementation() as (u: string, i?: RequestInit) => Promise<Response>;
      fetchMock.mockImplementation(async () => { throw new TypeError("Failed to fetch"); });
      fireEvent.pointerMove(window);
      await act(async () => { await vi.advanceTimersByTimeAsync(60_000); });
      expect(fetchMock.mock.calls.some(([u]) => u === "/admin/shifts/clock-heartbeat")).toBe(true);

      fetchMock.mockImplementation(answer);
      status = closedAuto(7, "2026-10-14T17:15:00Z");
      await act(async () => { await queryClient.refetchQueries({ queryKey: CLOCK_STATUS_KEY }); });
      await waitFor(() => expect(notices).toEqual(["You have been clocked out as your internet connection was lost."]));
      await act(async () => { await queryClient.refetchQueries({ queryKey: CLOCK_STATUS_KEY }); });
      expect(notices).toEqual(["You have been clocked out as your internet connection was lost."]);
    });

    it("a beat that fails after the server already closed the event (a laptop waking offline) says inactivity", async () => {
      vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"], shouldAdvanceTime: true });
      status = { ...idle(), open: open(7) };
      const { queryClient } = renderWithProviders(<ClockButton />);
      await screen.findByRole("button", { name: /^Clock out/ });
      const answer = fetchMock.getMockImplementation() as (u: string, i?: RequestInit) => Promise<Response>;
      fetchMock.mockImplementation(async () => { throw new TypeError("Failed to fetch"); });
      fireEvent.pointerMove(window);
      await act(async () => { await vi.advanceTimersByTimeAsync(60_000); });

      fetchMock.mockImplementation(answer);
      status = closedAuto(7, "2026-10-14T17:00:00Z");
      await act(async () => { await queryClient.refetchQueries({ queryKey: CLOCK_STATUS_KEY }); });
      await waitFor(() => expect(notices).toEqual(["You have been clocked out due to inactivity"]));
    });

    it("beats that keep failing past the close (an outage longer than the deadline) say the connection was lost", async () => {
      vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"], shouldAdvanceTime: true });
      vi.setSystemTime(new Date("2026-10-14T17:05:00Z"));
      status = { ...idle(), open: open(7) };
      const { queryClient } = renderWithProviders(<ClockButton />);
      await screen.findByRole("button", { name: /^Clock out/ });
      const answer = fetchMock.getMockImplementation() as (u: string, i?: RequestInit) => Promise<Response>;
      fetchMock.mockImplementation(async () => { throw new TypeError("Failed to fetch"); });
      for (let minute = 0; minute < 20; minute++) {
        fireEvent.pointerMove(window);
        await act(async () => { await vi.advanceTimersByTimeAsync(60_000); });
      }

      fetchMock.mockImplementation(answer);
      status = { ...closedAuto(7, "2026-10-14T17:15:00Z"), server_now: "2026-10-14T17:25:00Z" };
      await act(async () => { await queryClient.refetchQueries({ queryKey: CLOCK_STATUS_KEY }); });
      await waitFor(() => expect(notices).toEqual(["You have been clocked out as your internet connection was lost."]));
    });

    it("with no network failure, an HTTP error on the heartbeat still ends in the inactivity text", async () => {
      vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"], shouldAdvanceTime: true });
      status = { ...idle(), open: open(7) };
      const { queryClient } = renderWithProviders(<ClockButton />);
      await screen.findByRole("button", { name: /^Clock out/ });
      const answer = fetchMock.getMockImplementation() as (u: string, i?: RequestInit) => Promise<Response>;
      fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
        if (url === "/admin/shifts/clock-heartbeat") return jsonRes({ detail: "boom" }, 500);
        return answer(url, init);
      });
      fireEvent.keyDown(window, { key: "a" });
      await act(async () => { await vi.advanceTimersByTimeAsync(60_000); });

      status = closedAuto(7);
      await act(async () => { await queryClient.refetchQueries({ queryKey: CLOCK_STATUS_KEY }); });
      await waitFor(() => expect(notices).toEqual(["You have been clocked out due to inactivity"]));
    });

    it("a network failure followed by a successful status read no longer counts: a later Auto clock out is inactivity", async () => {
      vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"], shouldAdvanceTime: true });
      status = { ...idle(), open: open(7) };
      const { queryClient } = renderWithProviders(<ClockButton />);
      await screen.findByRole("button", { name: /^Clock out/ });
      const answer = fetchMock.getMockImplementation() as (u: string, i?: RequestInit) => Promise<Response>;
      fetchMock.mockImplementation(async () => { throw new TypeError("Failed to fetch"); });
      fireEvent.pointerMove(window);
      await act(async () => { await vi.advanceTimersByTimeAsync(60_000); });
      fetchMock.mockImplementation(answer);
      status = { ...status, server_now: "2026-10-14T17:06:00Z" };
      await act(async () => { await queryClient.refetchQueries({ queryKey: CLOCK_STATUS_KEY }); });
      await act(async () => { await new Promise((r) => setTimeout(r, 20)); });

      status = closedAuto(7);
      await act(async () => { await queryClient.refetchQueries({ queryKey: CLOCK_STATUS_KEY }); });
      await waitFor(() => expect(notices).toEqual(["You have been clocked out due to inactivity"]));
    });
  });

  it("does not announce an Auto clock out it never saw open, or a manual close", async () => {
    status = { ...idle(), last_closed: { clock_event_id: 22, out_utc: "2026-10-14T17:00:00Z", close_reason: "auto" } };
    const { queryClient } = renderWithProviders(<ClockButton />);
    await topButton();
    status = { ...idle(), open: open(23) };
    await act(async () => { await queryClient.refetchQueries({ queryKey: CLOCK_STATUS_KEY }); });
    status = { ...idle(), last_closed: { clock_event_id: 23, out_utc: "2026-10-14T17:00:00Z", close_reason: "manual" } };
    await act(async () => { await queryClient.refetchQueries({ queryKey: CLOCK_STATUS_KEY }); });
    await act(async () => { await new Promise((r) => setTimeout(r, 20)); });
    expect(notices).toEqual([]);
  });
});

describe("useClockHeartbeat", () => {
  function Beat({ minutes, id = 31 }: { minutes: number; id?: number | null }) {
    useClockHeartbeat(id === null ? null : open(id), minutes, () => {});
    return null;
  }
  const beats = () => posts().filter((p) => p.path === "/admin/shifts/clock-heartbeat").length;

  it("beats every 60 seconds, only after input since the last beat, and the answer replaces the status", async () => {
    vi.useFakeTimers();
    status = { ...idle(), open: open(31) };
    const { queryClient } = renderWithProviders(<Beat minutes={10} />);
    fireEvent.pointerMove(window);
    await act(async () => { await vi.advanceTimersByTimeAsync(59_000); });
    expect(beats()).toBe(0);
    await act(async () => { await vi.advanceTimersByTimeAsync(1_000); });
    expect(beats()).toBe(1);
    expect(queryClient.getQueryData(CLOCK_STATUS_KEY)).toEqual(status);

    await act(async () => { await vi.advanceTimersByTimeAsync(60_000); });
    expect(beats()).toBe(1);
    fireEvent.keyDown(window, { key: "a" });
    expect(beats()).toBe(2);
    for (let s = 0; s < 180; s++) {
      fireEvent.keyDown(window, { key: "a" });
      await act(async () => { await vi.advanceTimersByTimeAsync(1_000); });
    }
    expect(beats()).toBe(5);
  });

  it("input 10 s into a period beats at that period's end, not a full period later", async () => {
    vi.useFakeTimers();
    status = { ...idle(), open: open(31) };
    renderWithProviders(<Beat minutes={10} />);
    await act(async () => { await vi.advanceTimersByTimeAsync(10_000); });
    fireEvent.keyDown(window, { key: "a" });
    await act(async () => { await vi.advanceTimersByTimeAsync(49_000); });
    expect(beats()).toBe(0);
    await act(async () => { await vi.advanceTimersByTimeAsync(1_000); });
    expect(beats()).toBe(1);
  });

  it("back after 9.5 idle minutes of a 10 minute limit, the first input beats at once, then at most once a period", async () => {
    vi.useFakeTimers();
    status = { ...idle(), open: open(31) };
    renderWithProviders(<Beat minutes={10} />);
    await act(async () => { await vi.advanceTimersByTimeAsync(9.5 * 60_000); });
    expect(beats()).toBe(0);
    fireEvent.keyDown(window, { key: "a" });
    expect(beats()).toBe(1);
    fireEvent.keyDown(window, { key: "a" });
    await act(async () => { await vi.advanceTimersByTimeAsync(59_000); });
    expect(beats()).toBe(1);
    await act(async () => { await vi.advanceTimersByTimeAsync(1_000); });
    expect(beats()).toBe(2);
  });

  it.each([["after", 0], ["while", 3_000]])("a first beat lost to a waking network goes again on input %s it fails, before the limit", async (_when, failsAfter) => {
    vi.useFakeTimers();
    status = { ...idle(), open: open(31) };
    const answer = fetchMock.getMockImplementation() as (u: string, i?: RequestInit) => Promise<Response>;
    renderWithProviders(<Beat minutes={10} />);
    await act(async () => { await vi.advanceTimersByTimeAsync(9.5 * 60_000); });
    fetchMock.mockImplementation(async () => {
      await new Promise((r) => setTimeout(r, failsAfter));
      throw new TypeError("Failed to fetch");
    });
    fireEvent.keyDown(window, { key: "a" });
    expect(beats()).toBe(1);
    await act(async () => { await vi.advanceTimersByTimeAsync(failsAfter ? 1_000 : 10); });
    fireEvent.keyDown(window, { key: "a" });
    await act(async () => { await vi.advanceTimersByTimeAsync(failsAfter); });
    fetchMock.mockImplementation(answer);
    await act(async () => { await vi.advanceTimersByTimeAsync(5_000); });
    expect(beats()).toBe(2);
    await act(async () => { await vi.advanceTimersByTimeAsync(180_000); });
    expect(beats()).toBe(2);
  });

  it("a first beat that meets a restarting relay goes again on input 5 s later", async () => {
    vi.useFakeTimers();
    status = { ...idle(), open: open(31) };
    renderWithProviders(<Beat minutes={10} />);
    await act(async () => { await vi.advanceTimersByTimeAsync(9.5 * 60_000); });
    fetchMock.mockImplementation(async () => new Response("Bad Gateway", { status: 502 }));
    fireEvent.keyDown(window, { key: "a" });
    await act(async () => { await vi.advanceTimersByTimeAsync(10); });
    fireEvent.keyDown(window, { key: "a" });
    await act(async () => { await vi.advanceTimersByTimeAsync(5_000); });
    expect(beats()).toBe(2);
  });

  it("a beat that fails after unmount arms nothing", async () => {
    vi.useFakeTimers();
    status = { ...idle(), open: open(31) };
    const { unmount } = renderWithProviders(<Beat minutes={10} />);
    await act(async () => { await vi.advanceTimersByTimeAsync(60_000); });
    fetchMock.mockImplementation(async () => {
      await new Promise((r) => setTimeout(r, 1_000));
      throw new TypeError("Failed to fetch");
    });
    fireEvent.keyDown(window, { key: "a" });
    fireEvent.keyDown(window, { key: "a" });
    unmount();
    await act(async () => { await vi.advanceTimersByTimeAsync(120_000); });
    expect(beats()).toBe(1);
  });

  it("the clock set back an hour delays the beat by no more than a period", async () => {
    vi.useFakeTimers();
    status = { ...idle(), open: open(31) };
    renderWithProviders(<Beat minutes={10} />);
    vi.setSystemTime(Date.now() - 3_600_000);
    fireEvent.keyDown(window, { key: "a" });
    await act(async () => { await vi.advanceTimersByTimeAsync(60_000); });
    expect(beats()).toBe(1);
  });

  it("ClockHeartbeat, the button-less one Messages Pro mounts, beats after input and announces an Auto clock out", async () => {
    vi.useFakeTimers();
    status = { ...idle(), open: open(31) };
    const { container, queryClient } = renderWithProviders(<ClockHeartbeat />);
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    expect(container).toBeEmptyDOMElement();
    fireEvent.keyDown(window, { key: "a" });
    await act(async () => { await vi.advanceTimersByTimeAsync(60_000); });
    expect(beats()).toBe(1);

    status = { ...idle(), last_closed: { clock_event_id: 31, out_utc: "2026-10-14T17:00:00Z", close_reason: "auto" } };
    await act(async () => { await queryClient.refetchQueries({ queryKey: CLOCK_STATUS_KEY }); });
    await act(async () => { await vi.advanceTimersByTimeAsync(20); });
    expect(notices).toEqual(["You have been clocked out due to inactivity"]);
  });

  it("sends nothing with no open event", async () => {
    vi.useFakeTimers();
    renderWithProviders(<Beat minutes={10} id={null} />);
    fireEvent.pointerMove(window);
    await act(async () => { await vi.advanceTimersByTimeAsync(120_000); });
    expect(beats()).toBe(0);
  });

  it("beats every 30 seconds when Auto clock out is 3 minutes or less", async () => {
    vi.useFakeTimers();
    renderWithProviders(<Beat minutes={3} />);
    fireEvent.pointerDown(window);
    await act(async () => { await vi.advanceTimersByTimeAsync(30_000); });
    expect(beats()).toBe(1);
  });

  it("NIZ count guard: ClockHeartbeat stops polling /admin/shifts/clock-status when open is null", async () => {
    vi.useFakeTimers();
    status = { ...idle(), open: null };
    const statusReads = () => fetchMock.mock.calls.filter(([u]) => u === "/admin/shifts/clock-status").length;
    renderWithProviders(<ClockHeartbeat />);
    await act(async () => { await vi.advanceTimersByTimeAsync(50); });
    expect(statusReads()).toBe(1);
    await act(async () => { await vi.advanceTimersByTimeAsync(180_000); });
    expect(statusReads()).toBe(1);
  });

  it("idle, still picks up a clock opened on another device before Auto clock out could fire, then beats", async () => {
    vi.useFakeTimers();
    const { queryClient } = renderWithProviders(<ClockHeartbeat />);
    await act(async () => { await vi.advanceTimersByTimeAsync(50); });
    status = { ...status, open: open(44) };
    await act(async () => { await vi.advanceTimersByTimeAsync(5 * 60_000); });
    expect(queryClient.getQueryData<Status>(CLOCK_STATUS_KEY)?.open?.clock_event_id).toBe(44);
    fireEvent.keyDown(window, { key: "a" });
    await act(async () => { await vi.advanceTimersByTimeAsync(60_000); });
    expect(beats()).toBe(1);
  });
  it("idle, re-reads clock-status on window focus despite the app's long staleTime", async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: 3 * 24 * 60 * 60 * 1000 } } });
    const { queryClient } = renderWithProviders(<ClockHeartbeat />, client);
    await waitFor(() => expect(queryClient.getQueryData<Status>(CLOCK_STATUS_KEY)).toBeDefined());
    status = { ...status, open: open(45) };
    act(() => { focusManager.setFocused(false); focusManager.setFocused(true); });
    await waitFor(() => expect(queryClient.getQueryData<Status>(CLOCK_STATUS_KEY)?.open?.clock_event_id).toBe(45));
    focusManager.setFocused(undefined);
  });

  it("NIZ3 guard: useClockHeartbeat wakes 0 timers while idle or hidden, beats once on return, and once a period under steady input", async () => {
    vi.useFakeTimers();
    let ticks = 0;
    for (const name of ["setInterval", "setTimeout"] as const) {
      const orig = window[name].bind(window) as (cb: () => void, ms?: number) => number;
      vi.spyOn(window, name).mockImplementation(((cb: TimerHandler, ms?: number, ...args: unknown[]) => orig(() => {
        if (Number(ms) >= 1_000) ticks += 1;
        if (typeof cb === "function") cb(...args);
      }, ms)) as never);
    }
    try {
      status = { ...idle(), open: open(31) };
      renderWithProviders(<Beat minutes={10} />);
      await act(async () => { await vi.advanceTimersByTimeAsync(180_000); });
      expect(ticks).toBe(0);
      expect(beats()).toBe(0);

      fireEvent.pointerMove(window);
      expect(beats()).toBe(1);
      await act(async () => { await vi.advanceTimersByTimeAsync(180_000); });
      expect(ticks).toBe(0);
      expect(beats()).toBe(1);

      fireEvent.keyDown(window, { key: "a" });
      expect(beats()).toBe(2);
      for (let s = 0; s < 180; s++) {
        fireEvent.keyDown(window, { key: "a" });
        await act(async () => { await vi.advanceTimersByTimeAsync(1_000); });
      }
      expect(beats()).toBe(5);
      expect(ticks).toBe(3);
    } finally {
      vi.restoreAllMocks();
    }
  });

  it("NIZ3 guard: ClockButton Elapsed pauses to 0 ticks and 0 commits when hidden and catches up on visible", async () => {
    vi.useFakeTimers({ now: Date.parse("2026-10-14T17:05:00Z") });
    Object.defineProperty(document, "visibilityState", { configurable: true, value: "visible" });
    const origSetInterval = window.setInterval.bind(window);
    let clockTicks = 0;
    const periods: number[] = [];
    vi.spyOn(window, "setInterval").mockImplementation(((cb: TimerHandler, ms?: number, ...args: unknown[]) => {
      const period = Number(ms ?? 0);
      periods.push(period);
      return origSetInterval(() => {
        if (period <= 30_000) clockTicks += 1;
        if (typeof cb === "function") cb(...args);
      }, ms);
    }) as typeof window.setInterval);
    try {
      status = { ...idle(), open: open(7) };
      let commits = 0;
      const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
      client.setQueryData(CLOCK_STATUS_KEY, status);
      renderWithProviders(
        <Profiler id="clock-btn" onRender={() => { commits += 1; }}>
          <ClockButton />
        </Profiler>,
        client,
      );
      expect(screen.getByText("1 h 5 min")).toBeInTheDocument();
      expect(periods).not.toContain(30_000);

      Object.defineProperty(document, "visibilityState", { configurable: true, value: "hidden" });
      act(() => { document.dispatchEvent(new Event("visibilitychange")); });
      clockTicks = 0;
      const beforeHidden = commits;
      act(() => { vi.advanceTimersByTime(180_000); });
      expect(clockTicks).toBe(0);
      expect(commits).toBe(beforeHidden);

      Object.defineProperty(document, "visibilityState", { configurable: true, value: "visible" });
      act(() => { document.dispatchEvent(new Event("visibilitychange")); });
      expect(screen.getByText("1 h 8 min")).toBeInTheDocument();
    } finally {
      Object.defineProperty(document, "visibilityState", { configurable: true, value: "visible" });
      vi.restoreAllMocks();
    }
  });
});
