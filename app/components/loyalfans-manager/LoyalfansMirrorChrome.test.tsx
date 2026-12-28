import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";

import { jsonRes, renderWithProviders, settled } from "@/test-utils";
import type { FeatureFlags } from "@/lib/appliedSettings";
import { NO_FLAGS } from "@/lib/featureFlags";

const nav = vi.hoisted(() => ({ search: "", push: vi.fn(), replace: vi.fn() }));
vi.mock("next/navigation", () => ({
  usePathname: () => "/loyalfans-manager/home",
  useSearchParams: () => new URLSearchParams(nav.search),
  useRouter: () => ({ push: nav.push, replace: nav.replace }),
}));
type Acct = { id: string; nickname: string; platform: string; is_active: boolean; has_session: boolean; session_dead_at: string | null };
const acct = (id: string, nickname: string, platform = "loyalfans", dead = false): Acct =>
  ({ id, nickname, platform, is_active: true, has_session: true, session_dead_at: dead ? "2026-11-20T00:00:00Z" : null });
let accounts: Acct[] = [];
let status: "ok" | "pending" | "error" = "ok";
vi.mock("@/hooks/useAccounts", () => ({
  useAccounts: () => ({ isSuccess: status === "ok", isError: status === "error", data: status === "ok" ? { accounts, watchers: [] } : undefined }),
  useAccountLabel: (id: string | null) => accounts.find((a) => a.id === id)?.nickname ?? id ?? "",
  usePlatformAccounts: (on: string) => accounts.filter((a) => a.platform === on && !!a.has_session),
}));
let flags: FeatureFlags | undefined;
vi.mock("@/components/shell/useFlags", () => ({ useFlags: () => flags }));
import { LoyalfansMirrorChrome } from "./LoyalfansMirrorChrome";
import { LoyalfansMirrorFrame } from "./LoyalfansMirrorFrame";

const SRC = "/loyalfans-mirror/pages/home.html";

beforeEach(() => {
  flags = { ...NO_FLAGS, loyalfans_manager: true };
  nav.search = "";
  accounts = [];
  status = "ok";
});
afterEach(() => {
  cleanup();
  nav.push.mockClear();
  nav.replace.mockClear();
  window.history.replaceState(null, "", "/");
  vi.unstubAllGlobals();
});

const ME: Record<string, { username: string; name: string }> = {
  la: { username: "ava_test", name: "Ava Test" },
  lb: { username: "bea_test", name: "Bea Test" },
};
let reply: Record<string, () => void>;
beforeEach(() => {
  reply = {};
  vi.stubGlobal("fetch", vi.fn((url: string, init?: RequestInit) => {
    const id = new Headers(init?.headers).get("X-Account-Id") ?? "";
    if (!String(url).startsWith("/api/of/v2/users/me")) return Promise.resolve(jsonRes({}, 404));
    return new Promise<Response>((done, fail) => {
      init?.signal?.addEventListener("abort", () => fail(init.signal!.reason));
      reply[id] = () => done(jsonRes(ME[id]));
    });
  }));
});
const answer = async (id: string) => {
  await waitFor(() => expect(reply[id]).toBeTypeOf("function"));
  await act(async () => { reply[id]!(); });
  await settled();
};

describe("LoyalfansMirrorChrome", () => {
  const chrome = () => renderWithProviders(<LoyalfansMirrorChrome label="Home"><p>Mirror body</p></LoyalfansMirrorChrome>);
  const hints = () => ["loyalfans-no-creator-hint", "loyalfans-standin-hint"].map((id) => !!screen.queryByTestId(id));

  it("the picker lists only live LoyalFans Creators, shows the picked one without a hint, and writes ?creator=", () => {
    accounts = [acct("of1", "Olive OF", "onlyfans"), acct("la", "Ava nick"), acct("lb", "Bea nick"), acct("ldead", "Dead nick", "loyalfans", true)];
    nav.search = "creator=lb&tab=2";
    window.history.replaceState(null, "", `/loyalfans-manager/home?${nav.search}`);
    chrome();
    expect(hints()).toEqual([false, false]);
    expect(screen.getByRole("combobox", { name: "Creator" })).toHaveTextContent("Bea nick");
    fireEvent.click(screen.getByRole("combobox", { name: "Creator" }));
    const options = within(screen.getByRole("listbox")).getAllByRole("option");
    expect(options.map((o) => o.textContent)).toEqual([expect.stringContaining("Ava nick"), expect.stringContaining("Bea nick")]);
    fireEvent.click(options[0]);
    expect(nav.replace).toHaveBeenCalledWith("/loyalfans-manager/home?creator=la&tab=2", { scroll: false });
  });

  it.each(["", "creator=of1", "creator=ldead", "creator=gone"])("?%s falls back to the first LoyalFans Creator and says so", async (search) => {
    accounts = [acct("of1", "Olive OF", "onlyfans"), acct("ldead", "Dead nick", "loyalfans", true), acct("la", "Ava nick"), acct("lb", "Bea nick")];
    nav.search = search;
    chrome();
    expect(screen.getByRole("combobox", { name: "Creator" })).toHaveTextContent("Ava nick");
    expect(hints()).toEqual([false, true]);
    await answer("la");
    await waitFor(() => expect(screen.getByTestId("loyalfans-standin-hint")).toHaveTextContent("Showing Ava Test, pick a model to switch"));
  });

  it.each([
    ["pending", "pending", [acct("la", "Ava nick")], false, false],
    ["failed", "error", [acct("la", "Ava nick")], false, true],
    ["none", "ok", [], true, true],
    ["only another Platform's or dead Creators", "ok", [acct("of1", "Olive OF", "onlyfans"), acct("ldead", "Dead nick", "loyalfans", true)], true, true],
  ] as const)("accounts %s: no picker, \"none linked\" only when that is known, and no page before the accounts answer", (_, st, rows, hint, body) => {
    status = st;
    accounts = [...rows];
    chrome();
    expect(!!screen.queryByText("Mirror body")).toBe(body);
    expect(screen.queryByRole("combobox", { name: "Creator" })).toBeNull();
    expect(hints()).toEqual([hint, false]);
  });
});

describe("LoyalfansMirrorFrame identity", () => {
  const frame = () => screen.getByTitle("Home") as HTMLIFrameElement;
  const load = () => {
    const f = frame();
    const doc = f.contentDocument!;
    if (!doc.documentElement) doc.appendChild(doc.createElement("html"));
    doc.documentElement.innerHTML = '<body><h1>@yourmodel</h1><a class="user-handle" href="/loyalfans-manager/post">@yourmodel</a></body>';
    Object.defineProperty(doc, "readyState", { value: "complete", configurable: true });
    act(() => { f.dispatchEvent(new Event("load")); });
    return doc;
  };
  const who = (doc: Document) => [doc.querySelector("h1")!.textContent, doc.querySelector("a")!.textContent];
  const ui = () => <LoyalfansMirrorFrame src={SRC} title="Home" />;

  it("with no LoyalFans Creator the placeholders stay and no me is asked for", async () => {
    accounts = [acct("of1", "Olive OF", "onlyfans")];
    nav.search = "creator=of1";
    renderWithProviders(ui());
    expect(who(load())).toEqual(["@yourmodel", "@yourmodel"]);
    await settled();
    expect(reply).toEqual({});
  });

  it("a switch from A to B replaces the frame, links keep ?creator=, and a late answer for A never lands on B", async () => {
    accounts = [acct("la", "Ava nick"), acct("lb", "Bea nick")];
    nav.search = "creator=la";
    const { rerender } = renderWithProviders(ui());
    load();
    await waitFor(() => expect(reply.la).toBeTypeOf("function"));
    const frameA = frame();
    nav.search = "creator=lb";
    rerender(ui());
    expect(frame()).not.toBe(frameA);
    const docB = load();
    expect(who(docB)).toEqual(["@yourmodel", "@yourmodel"]);
    expect(docB.querySelector("a")!.getAttribute("href")).toBe("/loyalfans-manager/post?creator=lb");
    await answer("lb");
    await waitFor(() => expect(who(docB)).toEqual(["Bea Test", "@bea_test"]));
    await answer("la");
    expect(who(docB)).toEqual(["Bea Test", "@bea_test"]);
  });
});
