import { readFileSync } from "node:fs";
import path from "node:path";

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";

import { jsonRes, renderWithProviders } from "@/test-utils";
import { BODIES, FanslyManagerPage } from "@/components/fansly-manager/FanslyManagerPage";
import { FANSLY_MIRROR_BUILT } from "@/lib/fansly-mirror-pages";
import { FANSLY_NAV, findNavLink, isDivider, isGroup } from "@/lib/nav";
import { fanslyRouteOf } from "@/lib/fansly-mirror-route";
import type { FeatureFlags } from "@/lib/appliedSettings";
import { NO_FLAGS } from "@/lib/featureFlags";

let flags: FeatureFlags | undefined;
vi.mock("@/components/shell/useFlags", () => ({
  useFlags: () => flags,
  useFlag: (f?: keyof FeatureFlags) => (f ? flags?.[f] : true),
}));

const BASE_ACCOUNTS = [
  { id: "of-1", nickname: "Fixture OF", platform: "onlyfans", has_session: true },
  { id: "fy-1", nickname: "Fixture Fansly", platform: "fansly", has_session: true },
];
let ACCOUNTS: Array<Record<string, unknown>> = BASE_ACCOUNTS;
vi.mock("@/hooks/useAccounts", () => ({
  useAccounts: () => ({ isSuccess: true, data: { accounts: ACCOUNTS } }),
  useActiveAccounts: () => ACCOUNTS,
}));

let granted: Set<string> | null = null;
vi.mock("@/components/shell/useGrantedPages", async (orig) => ({
  ...(await orig<typeof import("@/components/shell/useGrantedPages")>()),
  useGrantedPages: () => granted,
}));

const ME = {
  id: "fy-1", name: "Fixture Creator", username: "fixturecreator", avatar: "https://cdn.test/a.jpg", header: "https://cdn.test/b.jpg",
  about: "Fixture bio line", followersCount: 1200, photosCount: 56, videosCount: 7,
};
const POSTS = { list: [{ id: 501, text: "Fixture wall post", postedAt: "2026-12-01T10:00:00Z", likesCount: 9, commentsCount: 2, media: [] }], hasMore: false };
let me: Response | null;
let posts: Response | null;

let fetchMock: ReturnType<typeof vi.fn>;
beforeEach(() => {
  flags = { ...NO_FLAGS, fansly_manager: true, fanvue_manager: true };
  ACCOUNTS = BASE_ACCOUNTS;
  granted = null;
  me = null;
  posts = null;
  fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    if (url === "/api/of/v2/users/me") return me ?? jsonRes(ME);
    if (url === "/api/of/v2/posts?limit=12&offset=0") return posts ?? jsonRes(POSTS);
    if (url === "/api/of/v2/users/notifications/count") return jsonRes({ all: 3, tips: 1 });
    if (url.startsWith("/api/of/v2/users/notifications?")) {
      return jsonRes({ list: [{ id: "n1", type: "tip", text: "Fixture Fan tipped $5", createdAt: null, isRead: false, user: { name: "Fixture Fan" } }] });
    }
    if (url === "/api/of/v2/subscriptions/count/all") return jsonRes({ subscribers: { active: 3, expired: 2, all: 5 } });
    if (url.startsWith("/api/of/v2/chats?")) return jsonRes({ list: [{ id: "g1", withUser: { id: "fan-1", name: "Fixture Fan" } }], hasMore: false });
    if (url === "/api/of/v2/lists?limit=50") return jsonRes({ list: [{ id: "l1", name: "Fixture Whales" }], hasMore: false });
    if (url === "/api/of/v2/schedules?limit=50") {
      return jsonRes({ list: [{ id: "900", type: "post", publishDateTime: "2030-05-20T12:00:00+00:00", entity: { id: "900", text: "Fixture post" } }] });
    }
    if (method === "DELETE" && url === "/api/of/v2/messages/queue/900") return jsonRes({ success: true });
    if (url.startsWith("/admin/stats/revenue?")) {
      return jsonRes({ rows: [{ kind: "tip", total_cents: 1500, count: 2 }, { kind: "ppv", total_cents: 1000, count: 1 }] });
    }
    return jsonRes({ detail: "unmocked" }, 404);
  });
  vi.stubGlobal("fetch", fetchMock);
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const header = (call: unknown[], name: string) => new Headers((call[1] as RequestInit | undefined)?.headers).get(name);

function pageGrants(href: string): string[] {
  const src = readFileSync(path.join(process.cwd(), "../service/permissions.py"), "utf8");
  const me = src.match(/^_ME = "([^"]+)"$/m)![1];
  const tuple = src.match(new RegExp(`^ {4}"${href}": \\("[^"]+", \\(([^)]*)\\)\\),$`, "m"))![1];
  return tuple.split(",").map((t) => t.trim()).filter(Boolean).map((t) => (t === "_ME" ? me : JSON.parse(t)));
}

describe("FanslyManagerPage", () => {
  it("has a body for every Built href", () => {
    const hrefs = FANSLY_NAV.flatMap((n) => (isDivider(n) ? [] : isGroup(n) ? n.children : [n]))
      .map((l) => l.href)
      .filter((h) => fanslyRouteOf(h.split("/")[2] ?? "", [], null, {})?.kind === "built");
    expect(hrefs).toEqual([
      "/fansly-manager/home", "/fansly-manager/profile", "/fansly-manager/vault", "/fansly-manager/scheduled", "/fansly-manager/lists",
      "/fansly-manager/messages", "/fansly-manager/notifications", "/fansly-manager/creator", "/fansly-manager/earning-statistics",
    ]);
    expect(Object.keys(BODIES).sort()).toEqual([...FANSLY_MIRROR_BUILT].sort());
  });

  it("Profile shows the creator's live name, handle, bio, counts, avatar, banner and own posts", async () => {
    const { container } = renderWithProviders(<FanslyManagerPage link={findNavLink("/fansly-manager/profile")!} />);
    expect(await screen.findByRole("heading", { name: "Fixture Creator" })).toBeInTheDocument();
    expect(screen.getByText("@fixturecreator")).toBeInTheDocument();
    expect(screen.getByText("Fixture bio line")).toBeInTheDocument();
    for (const [label, n] of [["Followers", "1,200"], ["Photos", "56"], ["Videos", "7"]]) {
      expect(screen.getByText(label).nextElementSibling).toHaveTextContent(n);
    }
    expect(screen.queryByText("Subscribers")).not.toBeInTheDocument();
    const srcs = [...container.querySelectorAll("img")].map((i) => decodeURIComponent(i.getAttribute("src") ?? ""));
    expect(srcs.some((s) => s.includes("https://cdn.test/a.jpg"))).toBe(true);
    expect(srcs.some((s) => s.includes("https://cdn.test/b.jpg"))).toBe(true);
    expect(await screen.findByText("Fixture wall post")).toBeInTheDocument();
    const read = fetchMock.mock.calls.find(([u]) => u === "/api/of/v2/posts?limit=12&offset=0")!;
    expect(header(read, "X-Account-Id")).toBe("fy-1");
  });

  it("Profile with an empty me shows dashes, and no posts says so", async () => {
    me = jsonRes({ id: "fy-1" });
    posts = jsonRes({ list: [], hasMore: false });
    renderWithProviders(<FanslyManagerPage link={findNavLink("/fansly-manager/profile")!} />);
    expect(await screen.findByText("No posts yet")).toBeInTheDocument();
    expect(await screen.findByRole("heading", { name: "—" })).toBeInTheDocument();
    expect(screen.getByText("Followers").nextElementSibling).toHaveTextContent("—");
  });

  it("Profile shows a retry on a failed me read and a failed posts read", async () => {
    me = jsonRes({ detail: "boom" }, 500);
    posts = jsonRes({ detail: "boom" }, 500);
    renderWithProviders(<FanslyManagerPage link={findNavLink("/fansly-manager/profile")!} />);
    expect(await screen.findByText("Could not load the profile.")).toBeInTheDocument();
    expect(await screen.findByText("Could not load posts.")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Retry" })).toHaveLength(2);
  });

  it("Home lists the creator's own latest posts with a New post link that opens the composer for that creator", async () => {
    renderWithProviders(<FanslyManagerPage link={findNavLink("/fansly-manager/home")!} />);
    expect(await screen.findByText("Fixture wall post")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "New post" })).toHaveAttribute(
      "href", "/analytics/message-dashboard?tab=myfeed&creator=fy-1&compose=1",
    );
  });

  it("Home hides New post without the Message dashboard page grant", async () => {
    granted = new Set(["/fansly-manager/home"]);
    renderWithProviders(<FanslyManagerPage link={findNavLink("/fansly-manager/home")!} />);
    expect(await screen.findByText("Fixture wall post")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "New post" })).not.toBeInTheDocument();
    cleanup();
    granted = new Set(["/fansly-manager/home", "/analytics/message-dashboard"]);
    renderWithProviders(<FanslyManagerPage link={findNavLink("/fansly-manager/home")!} />);
    expect(await screen.findByRole("link", { name: "New post" })).toBeInTheDocument();
  });

  it.each([
    ["no session", { has_session: false }],
    ["a dead session", { has_session: true, session_dead_at: "2026-12-01T00:00:00Z" }],
  ])("skips a Fansly creator with %s and reads as the connected one", async (_, dead) => {
    ACCOUNTS = [{ id: "fy-0", nickname: "Fixture Gone", platform: "fansly", ...dead }, ...BASE_ACCOUNTS];
    renderWithProviders(<FanslyManagerPage link={findNavLink("/fansly-manager/home")!} />);
    expect(await screen.findByText("Fixture wall post")).toBeInTheDocument();
    const read = fetchMock.mock.calls.find(([u]) => u === "/api/of/v2/posts?limit=12&offset=0")!;
    expect(header(read, "X-Account-Id")).toBe("fy-1");
    expect(fetchMock.mock.calls.some((c) => header(c, "X-Account-Id") === "fy-0")).toBe(false);
    expect(screen.queryByText("Fixture Gone")).not.toBeInTheDocument();
  });

  it("Home shows a placeholder while loading, then the empty and error states", async () => {
    posts = jsonRes({ list: [], hasMore: false });
    const { container } = renderWithProviders(<FanslyManagerPage link={findNavLink("/fansly-manager/home")!} />);
    expect(container.querySelectorAll("[data-loading]").length).toBeGreaterThan(0);
    expect(await screen.findByText("No posts yet")).toBeInTheDocument();
    cleanup();
    posts = jsonRes({ detail: "boom" }, 500);
    renderWithProviders(<FanslyManagerPage link={findNavLink("/fansly-manager/home")!} />);
    expect(await screen.findByText("Could not load posts.")).toBeInTheDocument();
  });

  it.each([
    ["/fansly-manager/home", "Fixture wall post", null], ["/fansly-manager/profile", "Fixture wall post", null],
    ["/fansly-manager/messages", "Fixture Fan", null], ["/fansly-manager/creator", "$25", new Set(["/fansly-manager/creator"])],
  ])("%s reads only routes its FANSLY_PAGES tuple grants", async (href, shown, only) => {
    granted = only;
    renderWithProviders(<FanslyManagerPage link={findNavLink(href)!} />);
    expect(await screen.findByText(shown)).toBeInTheDocument();
    const grants = [...pageGrants(href), "/admin/settings/applied"];
    const paths = [...new Set(fetchMock.mock.calls.map(([u]) => String(u).split("?")[0]))];
    expect(paths.length).toBeGreaterThan(0);
    expect(paths.filter((p) => !grants.some((g) => (g.endsWith("/") ? p.startsWith(g) && p.length > g.length : p === g || p.startsWith(`${g}/`))))).toEqual([]);
  });

  it("with the flag off a direct visit is not available and reads nothing", () => {
    flags = { ...NO_FLAGS, fanvue_manager: true };
    renderWithProviders(<FanslyManagerPage link={findNavLink("/fansly-manager/notifications")!} />);
    expect(screen.getByText("Notifications is not available.")).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("waits for the flags rather than flash not available: placeholder rows, no text", () => {
    flags = undefined;
    const { container } = renderWithProviders(<FanslyManagerPage link={findNavLink("/fansly-manager/lists")!} />);
    expect(container.querySelectorAll("[data-loading]").length).toBeGreaterThan(0);
    expect(container.textContent).toBe("");
  });

  it("Notifications reads the feed and counts for the Fansly creator", async () => {
    renderWithProviders(<FanslyManagerPage link={findNavLink("/fansly-manager/notifications")!} />);
    expect(await screen.findByText("Fixture Fan tipped $5")).toBeInTheDocument();
    const feed = fetchMock.mock.calls.find(([u]) => String(u).startsWith("/api/of/v2/users/notifications?"))!;
    expect(header(feed, "X-Account-Id")).toBe("fy-1");
    expect(screen.getByLabelText("Unread")).toBeInTheDocument();
  });

  it("Notifications never posts mark-read, since Fansly lacks it, and keeps the unread dot", async () => {
    renderWithProviders(<FanslyManagerPage link={findNavLink("/fansly-manager/notifications")!} />);
    expect(await screen.findByLabelText("Unread")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: /Tips/ }));
    fireEvent.click(screen.getByRole("tab", { name: /All/ }));
    await new Promise((r) => setTimeout(r, 30));
    expect(fetchMock.mock.calls.filter(([u]) => u === "/api/of/v2/users/notifications/read")).toHaveLength(0);
  });

  it("Lists shows the names and Create list posts the name", async () => {
    renderWithProviders(<FanslyManagerPage link={findNavLink("/fansly-manager/lists")!} />);
    expect(await screen.findByText("Fixture Whales")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Create list" }));
    fireEvent.change(screen.getByLabelText("List name"), { target: { value: " Fixture New " } });
    fetchMock.mockImplementationOnce(async () => jsonRes({ id: "l2", name: "Fixture New" }));
    fireEvent.click(screen.getByRole("button", { name: "Create" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    const post = fetchMock.mock.calls.find(([, i]) => (i as RequestInit | undefined)?.method === "POST")!;
    expect(post[0]).toBe("/api/of/v2/lists");
    expect(JSON.parse(String((post[1] as RequestInit).body))).toEqual({ name: "Fixture New" });
    expect(header(post, "X-Account-Id")).toBe("fy-1");
  });

  it("Scheduled lists the queued post and Cancel deletes its queue item", async () => {
    renderWithProviders(<FanslyManagerPage link={findNavLink("/fansly-manager/scheduled")!} />);
    expect(await screen.findByText("Fixture post")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    fireEvent.click(screen.getByRole("button", { name: "Cancel post" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    const del = fetchMock.mock.calls.find(([, i]) => (i as RequestInit | undefined)?.method === "DELETE")!;
    expect(del[0]).toBe("/api/of/v2/messages/queue/900");
    expect(header(del, "X-Account-Id")).toBe("fy-1");
  });

  it("Earning statistics sums our recorded purchases for the Fansly creator", async () => {
    renderWithProviders(<FanslyManagerPage link={findNavLink("/fansly-manager/earning-statistics")!} />);
    expect(await screen.findByTestId("fansly-earnings-total")).toHaveTextContent(/^\$25$/);
    expect(screen.getAllByText("Purchases recorded by us").length).toBeGreaterThan(0);
    const url = String(fetchMock.mock.calls.find(([u]) => String(u).startsWith("/admin/stats/revenue?"))![0]);
    const qs = new URLSearchParams(url.split("?")[1]);
    expect(qs.get("account_id")).toBe("fy-1");
    expect(qs.get("group_by")).toBe("kind");
    expect(qs.get("from")).toMatch(/^\d{4}-\d{2}-\d{2}$/);
  });
});
