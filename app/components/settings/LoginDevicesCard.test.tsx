import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";

import { jsonRes, renderWithProviders } from "@/test-utils";
import { UserProvider } from "@/contexts/UserContext";
import SecurityPersonalTab from "@/components/settings/SecurityPersonalTab";
import { deviceLine, type LoginDevice } from "@/components/settings/LoginDevicesCard";

const NOW = Date.parse("2026-12-16T12:00:00Z");
const iso = (msAgo: number) => new Date(Date.now() - msAgo).toISOString();
const H = 3_600_000;

let fetchMock: ReturnType<typeof vi.fn>;
let flag: boolean;
let sessions: LoginDevice[];

const posts = () =>
  fetchMock.mock.calls.filter(([, init]) => init?.method === "POST").map(([url]) => String(url));
const sessionGets = () =>
  fetchMock.mock.calls.filter(([url, init]) => url === "/auth/sessions" && (init?.method ?? "GET") === "GET").length;

beforeEach(() => {
  flag = true;
  sessions = [
    { sid: "s1", device: { kind: "desktop", os: "Mac", browser: "Chrome" }, country: "SI", created_at: iso(48 * H), last_seen_at: iso(0), current: true },
    { sid: "s2", device: { kind: "phone", os: "iPhone", browser: "Safari" }, country: "AT", created_at: iso(24 * H), last_seen_at: iso(3 * H), current: false },
  ];
  fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    if (url === "/auth/me") return jsonRes({ user_id: "u1", username: "alphaone" });
    if (url.startsWith("/admin/settings/applied")) return jsonRes(flag ? { login_devices: true } : {});
    if (url === "/auth/sessions") return jsonRes({ sessions });
    if (url === "/auth/sessions/s2/logout" && init?.method === "POST") {
      sessions = sessions.filter((s) => s.sid !== "s2");
      return jsonRes({ ok: true });
    }
    if (url === "/auth/sessions/revoke-others") {
      sessions = sessions.filter((s) => s.current);
      return jsonRes({ ok: true });
    }
    return jsonRes({ detail: "unmocked" }, 404);
  });
  vi.stubGlobal("fetch", fetchMock);
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const mount = () => renderWithProviders(<UserProvider><SecurityPersonalTab /></UserProvider>);

describe("deviceLine", () => {
  const d = (over: Partial<LoginDevice>): LoginDevice => ({
    sid: "x", device: { kind: "desktop", os: "Mac", browser: "Chrome" }, country: "SI",
    created_at: null, last_seen_at: new Date(NOW).toISOString(), current: false, ...over,
  });
  const at = (msAgo: number) => new Date(NOW - msAgo).toISOString();
  it.each<[string, LoginDevice, string]>([
    ["just seen", d({}), "Chrome on Mac · SI · Active now"],
    ["9 min ago is still active (5 min touch)", d({ last_seen_at: at(9 * 60_000) }), "Chrome on Mac · SI · Active now"],
    ["25 min ago", d({ last_seen_at: at(25 * 60_000) }), "Chrome on Mac · SI · 25 min ago"],
    ["3 h ago", d({ last_seen_at: at(3 * H) }), "Chrome on Mac · SI · 3 h ago"],
    ["2 d ago", d({ last_seen_at: at(50 * H) }), "Chrome on Mac · SI · 2 d ago"],
    ["this device is active now", d({ last_seen_at: at(5 * H), current: true }), "Chrome on Mac · SI · Active now"],
    ["no country", d({ country: null, last_seen_at: at(3 * H) }), "Chrome on Mac · 3 h ago"],
    ["unknown OS", d({ device: { kind: "desktop", os: "Unknown", browser: "Browser" } }), "Browser · SI · Active now"],
    ["the app", d({ device: { kind: "app", os: "Android", browser: "Inflowwww app" } }), "Inflowwww app on Android · SI · Active now"],
  ])("%s", (_name, s, want) => expect(deviceLine(s, NOW)).toBe(want));
});

describe("Where you're logged in", () => {
  it("lists each device with its line, marks this device, and offers Log out on the others", async () => {
    mount();
    const list = await screen.findByRole("list", { name: "Where you're logged in" });
    const rows = within(list).getAllByRole("listitem");
    expect(rows).toHaveLength(2);
    expect(rows[0]).toHaveTextContent("Chrome on Mac · SI · Active now");
    expect(within(rows[0]).getByText("This device")).toBeInTheDocument();
    expect(within(rows[0]).queryByRole("button", { name: "Log out" })).toBeNull();
    expect(rows[1]).toHaveTextContent("Safari on iPhone · AT · 3 h ago");
    expect(within(rows[1]).queryByText("This device")).toBeNull();
    expect(within(rows[1]).getByRole("button", { name: "Log out" })).toBeEnabled();
    expect(rows[1].className).toMatch(/flex-wrap/);
  });

  it("Log out posts to /auth/sessions/{sid}/logout and refetches the list", async () => {
    mount();
    const list = await screen.findByRole("list", { name: "Where you're logged in" });
    const before = sessionGets();
    fireEvent.click(within(list).getByRole("button", { name: "Log out" }));
    await waitFor(() => expect(within(list).getAllByRole("listitem")).toHaveLength(1));
    expect(posts()).toEqual(["/auth/sessions/s2/logout"]);
    expect(sessionGets()).toBeGreaterThan(before);
  });

  it("a double click on Log out sends one POST", async () => {
    mount();
    const list = await screen.findByRole("list", { name: "Where you're logged in" });
    const b = within(list).getByRole("button", { name: "Log out" });
    fireEvent.click(b);
    fireEvent.click(b);
    await waitFor(() => expect(within(list).getAllByRole("listitem")).toHaveLength(1));
    expect(posts()).toEqual(["/auth/sessions/s2/logout"]);
  });

  it("Log out other sessions refreshes the list", async () => {
    mount();
    const list = await screen.findByRole("list", { name: "Where you're logged in" });
    fireEvent.click(screen.getByRole("button", { name: "Log out other sessions" }));
    await waitFor(() => expect(within(list).getAllByRole("listitem")).toHaveLength(1));
    expect(posts()).toEqual(["/auth/sessions/revoke-others"]);
  });

  it("is hidden and never asks for the list when applied settings lack login_devices", async () => {
    flag = false;
    const { queryClient } = mount();
    expect(await screen.findByText("You are signed in as alphaone.")).toBeInTheDocument();
    await waitFor(() => expect(fetchMock.mock.calls.some(([url]) => String(url).startsWith("/admin/settings/applied"))).toBe(true));
    await waitFor(() => expect(queryClient.isFetching()).toBe(0));
    await act(() => new Promise((r) => setTimeout(r, 0)));
    expect(screen.queryByText("Where you're logged in")).toBeNull();
    expect(sessionGets()).toBe(0);
  });
});
