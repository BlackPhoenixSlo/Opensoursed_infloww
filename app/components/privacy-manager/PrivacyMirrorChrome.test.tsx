import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";

import { jsonRes, renderWithProviders, settled } from "@/test-utils";
import type { FeatureFlags } from "@/lib/appliedSettings";
import { NO_FLAGS } from "@/lib/featureFlags";

const nav = vi.hoisted(() => ({ search: "", push: vi.fn(), replace: vi.fn() }));
vi.mock("next/navigation", () => ({
  usePathname: () => "/privacy-manager/home",
  useSearchParams: () => new URLSearchParams(nav.search),
  useRouter: () => ({ push: nav.push, replace: nav.replace }),
}));
type Acct = { id: string; nickname: string; platform: string; is_active: boolean; has_session: boolean; session_dead_at: string | null };
const acct = (id: string, nickname: string, platform = "privacy", dead = false): Acct =>
  ({ id, nickname, platform, is_active: true, has_session: true, session_dead_at: dead ? "2026-11-20T00:00:00Z" : null });
let accounts: Acct[] = [];
let status: "ok" | "pending" | "error" = "ok";
vi.mock("@/hooks/useAccounts", () => ({
  useAccounts: () => ({ isSuccess: status === "ok", isError: status === "error", data: status === "ok" ? { accounts, watchers: [] } : undefined }),
  usePlatformAccounts: (on: string) => accounts.filter((a) => a.platform === on && !!a.has_session),
}));
let flags: FeatureFlags | undefined;
vi.mock("@/components/shell/useFlags", () => ({ useFlags: () => flags }));
const forced = vi.hoisted(() => ({ shown: undefined as string | undefined }));
vi.mock("@/lib/mirrorPick", async (orig) => {
  const actual = await orig<typeof import("@/lib/mirrorPick")>();
  return {
    ...actual,
    useMirrorPick: (platform: Parameters<typeof actual.useMirrorPick>[0]) => (forced.shown ? { failed: false, live: [], pick: { kind: "picked", accountId: forced.shown }, shown: forced.shown } : actual.useMirrorPick(platform)),
  };
});

import { PrivacyMirrorChrome } from "./PrivacyMirrorChrome";
import { PrivacyMirrorFrame } from "./PrivacyMirrorFrame";

const SRC = "/privacy-mirror/pages/home/index.html";

beforeEach(() => {
  flags = { ...NO_FLAGS, privacy_manager: true };
  nav.search = "";
  accounts = [];
  status = "ok";
});
afterEach(() => {
  cleanup();
  nav.push.mockClear();
  nav.replace.mockClear();
  window.history.replaceState(null, "", "/");
  forced.shown = undefined;
  vi.unstubAllGlobals();
});

describe("PrivacyMirrorChrome", () => {
  it("heads a mirror page with its nav label in a thin bar over the same-origin frame", () => {
    renderWithProviders(<PrivacyMirrorChrome label="Homepage"><PrivacyMirrorFrame src={SRC} title="Homepage: Home" /></PrivacyMirrorChrome>);
    expect(screen.getByRole("heading", { name: "Homepage" })).toBeInTheDocument();
    expect(screen.getByTitle("Homepage: Home")).toHaveAttribute("src", SRC);
  });

  it("with no privacy.com.br creator, the frame stays under a hint instead of the NoCreators panel, placeholders kept", () => {
    nav.search = "creator=B";
    renderWithProviders(<PrivacyMirrorChrome label="Homepage"><PrivacyMirrorFrame src={SRC} title="Homepage: Home" /></PrivacyMirrorChrome>);
    expect(screen.getByTestId("privacy-no-creator-hint")).toHaveTextContent("No privacy.com.br creator linked yet");
    expect(screen.queryByText(/You have not yet tied a creator/)).toBeNull();
    expect(screen.queryByRole("link", { name: "Link account" })).toBeNull();
    const frame = screen.getByTitle("Homepage: Home") as HTMLIFrameElement;
    const doc = frame.contentDocument!;
    if (!doc.documentElement) doc.appendChild(doc.createElement("html"));
    doc.documentElement.innerHTML = '<body><h1 title="@yourmodel">Your Model</h1><img data-oi-avatar src="data:,"></body>';
    Object.defineProperty(doc, "readyState", { value: "complete", configurable: true });
    act(() => { frame.dispatchEvent(new Event("load")); });
    expect(doc.querySelector("h1")!.textContent).toBe("Your Model");
    expect(doc.querySelector("h1")!.getAttribute("title")).toBe("@yourmodel");
    expect(doc.querySelector("img")!.getAttribute("src")).toBe("data:,");
  });
});

describe("PrivacyMirrorChrome picks from the privacy.com.br Creators", () => {
  const chrome = () => renderWithProviders(<PrivacyMirrorChrome label="Homepage"><p>Mirror body</p></PrivacyMirrorChrome>);

  it("the picker lists only live privacy.com.br Creators, shows the picked one, and writes ?creator= with router.replace", () => {
    accounts = [acct("of1", "Olive OF", "onlyfans"), acct("fy1", "Faye F", "fansly"), acct("pa", "Ava nick"), acct("pb", "Bea nick"), acct("pdead", "Dead nick", "privacy", true)];
    nav.search = "creator=pb&tab=2";
    window.history.replaceState(null, "", `/privacy-manager/home?${nav.search}`);
    chrome();
    expect(screen.queryByTestId("privacy-no-creator-hint")).toBeNull();
    expect(screen.getByRole("combobox", { name: "Creator" })).toHaveTextContent("Bea nick");
    fireEvent.click(screen.getByRole("combobox", { name: "Creator" }));
    const options = within(screen.getByRole("listbox")).getAllByRole("option");
    expect(options.map((o) => o.textContent)).toEqual([expect.stringContaining("Ava nick"), expect.stringContaining("Bea nick")]);
    fireEvent.click(within(screen.getByRole("listbox")).getByRole("option", { name: /Ava nick/ }));
    expect(nav.replace).toHaveBeenCalledWith("/privacy-manager/home?creator=pa&tab=2", { scroll: false });
  });

  it.each([
    ["pending", "pending", [acct("pa", "Ava nick")], false],
    ["failed", "error", [acct("pa", "Ava nick")], true],
    ["only another Platform's or dead Creators", "ok", [acct("of1", "Olive OF", "onlyfans"), acct("pdead", "Dead nick", "privacy", true)], true],
  ] as const)("accounts %s: no picker; the hint shows only once the load settles with none", (_, st, rows, hint) => {
    status = st;
    accounts = [...rows];
    chrome();
    expect(screen.getByText("Mirror body")).toBeInTheDocument();
    expect(screen.queryByRole("combobox", { name: "Creator" })).toBeNull();
    expect(!!screen.queryByTestId("privacy-no-creator-hint")).toBe(hint);
  });
});

describe("PrivacyMirrorFrame", () => {
  const mount = (search: string) => {
    nav.search = search;
    const utils = renderWithProviders(<PrivacyMirrorFrame src={SRC} title="Homepage: Home" />);
    const frame = screen.getByTitle("Homepage: Home") as HTMLIFrameElement;
    const doc = frame.contentDocument!;
    if (!doc.documentElement) doc.appendChild(doc.createElement("html"));
    const load = (body: string) => {
      doc.documentElement.innerHTML = `<body>${body}</body>`;
      Object.defineProperty(doc, "readyState", { value: "complete", configurable: true });
      act(() => { frame.dispatchEvent(new Event("load")); });
    };
    const click = (href: string, init: MouseEventInit = {}) => {
      load(`<a href="${href}"><span>go</span></a>`);
      const ev = new MouseEvent("click", { bubbles: true, cancelable: true, button: 0, ...init });
      doc.querySelector("span")!.dispatchEvent(ev);
      return { ev, href: doc.querySelector("a")!.getAttribute("href") };
    };
    return { ...utils, frame, doc, load, click };
  };

  it("a plain left click on an in-frame /privacy-manager/ link moves the app router, keeping ?creator=", () => {
    const { click } = mount("creator=B");
    expect(click("/privacy-manager/chat").ev.defaultPrevented).toBe(true);
    expect(nav.push).toHaveBeenCalledWith("/privacy-manager/chat?creator=B");
  });

  it("with no creator in the URL the router move carries none", () => {
    const { click } = mount("");
    click("/privacy-manager/home/state-post-create");
    expect(nav.push).toHaveBeenCalledWith("/privacy-manager/home/state-post-create");
  });

  it("a # click does nothing", () => {
    const { click } = mount("creator=B");
    expect(click("#").ev.defaultPrevented).toBe(true);
    expect(nav.push).not.toHaveBeenCalled();
  });

  it.each([{ metaKey: true }, { ctrlKey: true }, { shiftKey: true }, { altKey: true }, { button: 1 }])("a modified click %o opens the browser's new tab on a link that keeps ?creator=", (init) => {
    const { click } = mount("creator=B");
    const { ev, href } = click("/privacy-manager/chat?tab=2", init);
    expect(ev.defaultPrevented).toBe(false);
    expect(href).toBe("/privacy-manager/chat?tab=2&creator=B");
    expect(nav.push).not.toHaveBeenCalled();
  });

  it("a loaded page's /privacy-manager/ links already carry ?creator= for middle-click and the context menu", () => {
    const { doc, load } = mount("creator=B");
    load('<a id="in" href="/privacy-manager/home"></a><a id="out" href="/privacy-mirror/static/x.css"></a><a id="hash" href="#"></a>');
    expect(doc.getElementById("in")!.getAttribute("href")).toBe("/privacy-manager/home?creator=B");
    expect(doc.getElementById("out")!.getAttribute("href")).toBe("/privacy-mirror/static/x.css");
    expect(doc.getElementById("hash")!.getAttribute("href")).toBe("#");
  });

  it("a link outside /privacy-manager is left to the browser untouched", () => {
    const { click } = mount("creator=B");
    const { ev, href } = click("/privacy-mirror/static/x.css");
    expect(ev.defaultPrevented).toBe(false);
    expect(href).toBe("/privacy-mirror/static/x.css");
    expect(nav.push).not.toHaveBeenCalled();
  });

  it("a creator switch remounts the frame", () => {
    const { frame, rerender } = mount("creator=A");
    rerender(<PrivacyMirrorFrame src={SRC} title="Homepage: Home" />);
    expect(screen.getByTitle("Homepage: Home")).toBe(frame);
    nav.search = "creator=B";
    rerender(<PrivacyMirrorFrame src={SRC} title="Homepage: Home" />);
    expect(screen.getByTitle("Homepage: Home")).not.toBe(frame);
  });
});

describe("PrivacyMirrorFrame identity", () => {
  const ME: Record<string, { username: string; name: string }> = {
    pa: { username: "ava_test", name: "Ava Test" },
    pb: { username: "bea_test", name: "Bea Test" },
  };
  const PAGE = '<head><title>Your Model</title></head><body><h1 title="@yourmodel">Your Model</h1></body>';
  let reply: Record<string, () => void>;
  beforeEach(() => {
    reply = {};
    vi.stubGlobal("fetch", vi.fn((url: string, init?: RequestInit) => {
      const id = new Headers(init?.headers).get("X-Account-Id") ?? "";
      if (!String(url).startsWith("/api/of/v2/users/me")) return Promise.resolve(jsonRes({}, 404));
      return new Promise<Response>((done) => { reply[id] = () => done(jsonRes(ME[id])); });
    }));
  });
  const frame = () => screen.getByTitle("Homepage: Home") as HTMLIFrameElement;
  const load = () => {
    const f = frame();
    const doc = f.contentDocument!;
    if (!doc.documentElement) doc.appendChild(doc.createElement("html"));
    doc.documentElement.innerHTML = PAGE;
    Object.defineProperty(doc, "readyState", { value: "complete", configurable: true });
    act(() => { f.dispatchEvent(new Event("load")); });
    return doc;
  };
  const asked = (id: string) => waitFor(() => expect(reply[id]).toBeTypeOf("function"));
  const answer = async (id: string) => {
    await asked(id);
    await act(async () => { reply[id]!(); });
    await settled();
  };
  const h1 = (doc: Document) => doc.querySelector("h1")!;
  const ui = () => <PrivacyMirrorFrame src={SRC} title="Homepage: Home" />;

  it("a switch from A to B with the URL held replaces the frame, and B's page never shows A while B's me loads", async () => {
    forced.shown = "pa";
    nav.search = "creator=pa";
    const { rerender } = renderWithProviders(ui());
    const docA = load();
    await answer("pa");
    await waitFor(() => expect(h1(docA).textContent).toBe("Ava Test"));
    const frameA = frame();
    forced.shown = "pb";
    rerender(ui());
    expect(frame()).not.toBe(frameA);
    const docB = load();
    expect(docB.documentElement.outerHTML).not.toMatch(/ava_test|Ava Test/);
    expect(docB.querySelector("h1")!.textContent).toBe("Your Model");
    await answer("pb");
    await waitFor(() => expect(h1(docB).textContent).toBe("Bea Test"));
    expect(docB.title).toBe("Bea Test");
    expect(docB.documentElement.outerHTML).not.toMatch(/ava_test|Ava Test/);
  });

  it("A's me answering after B's never lands on B's frame", async () => {
    forced.shown = "pa";
    const { rerender } = renderWithProviders(ui());
    load();
    await asked("pa");
    forced.shown = "pb";
    rerender(ui());
    const docB = load();
    await answer("pb");
    await waitFor(() => expect(h1(docB).textContent).toBe("Bea Test"));
    await answer("pa");
    await settled();
    expect(h1(docB).textContent).toBe("Bea Test");
    expect(h1(docB).getAttribute("title")).toBe("@bea_test");
    expect(docB.documentElement.outerHTML).not.toMatch(/ava_test|Ava Test/);
  });
});
