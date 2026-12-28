import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, screen } from "@testing-library/react";
import type { ReactElement } from "react";

import { renderWithProviders, settled } from "@/test-utils";
import type { FeatureFlags } from "@/lib/appliedSettings";
import { NO_FLAGS } from "@/lib/featureFlags";
import { NOT_CAPTURED } from "@/lib/loyalfans-mirror-not-captured";

const nav = vi.hoisted(() => ({ search: "", pathname: "", push: vi.fn() }));
vi.mock("next/navigation", () => ({
  notFound: () => {
    throw new Error("NEXT_NOT_FOUND");
  },
  redirect: (to: string) => {
    throw new Error(`NEXT_REDIRECT ${to}`);
  },
  usePathname: () => nav.pathname,
  useSearchParams: () => new URLSearchParams(nav.search),
  useRouter: () => ({ push: nav.push, replace: vi.fn() }),
}));
vi.mock("@/lib/plugins.generated.register", () => ({ PLUGINS: [] }));
let flags: FeatureFlags | undefined;
vi.mock("@/components/shell/useFlags", () => ({ useFlags: () => flags }));
let granted: Set<string> | null = null;
vi.mock("@/components/shell/useGrantedPages", () => ({ useGrantedPages: () => granted }));
vi.mock("@/components/shell/useIsChatterOnly", () => ({ useIsChatterOnly: () => false }));
vi.mock("@/lib/appliedSettings", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/appliedSettings")>()),
  useAppliedSettings: () => ({ isLoading: false }),
}));
vi.mock("@/hooks/useAccounts", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/hooks/useAccounts")>()),
  usePlatformAccounts: () => [],
  useAccounts: () => ({ isSuccess: true, isError: false, data: { accounts: [], watchers: [] } }),
}));
vi.mock("@/lib/loyalfans-mirror-pages", () => ({
  LOYALFANS_MIRROR_PAGES: { home: "Home", messages: "Messages", "messages/state-filters": "Filters", "settings/profile": "Profile settings" },
}));

import DeniedPageGate from "@/components/shell/DeniedPage";
import { navDataMod } from "@/lib/navDataLazy";
import Page, { generateMetadata } from "./page";

beforeAll(async () => { await navDataMod.preload(); });

const props = (id: string, creator?: string) => ({ params: Promise.resolve({ path: id.split("/") }), searchParams: Promise.resolve({ creator }) });
async function open(id: string) {
  nav.pathname = `/loyalfans-manager/${id}`;
  const page = (await Page(props(id))) as ReactElement;
  return renderWithProviders(<DeniedPageGate>{page}</DeniedPageGate>);
}

beforeEach(() => {
  flags = { ...NO_FLAGS, loyalfans_manager: true };
  granted = null;
  nav.search = "";
});
afterEach(() => {
  cleanup();
  nav.push.mockClear();
  document.documentElement.removeAttribute("data-theme");
  vi.unstubAllGlobals();
});

function load(title: string, body: string) {
  const frame = screen.getByTitle(title) as HTMLIFrameElement;
  const doc = frame.contentDocument!;
  if (!doc.documentElement) doc.appendChild(doc.createElement("html"));
  doc.documentElement.innerHTML = `<head></head><body>${body}</body>`;
  Object.defineProperty(doc, "readyState", { value: "complete", configurable: true });
  act(() => { frame.dispatchEvent(new Event("load")); });
  return { frame, doc };
}

describe("/loyalfans-manager/[...path]", () => {
  it("a mirror page opens in our frame under its label with no creator linked, placeholders kept, nothing fetched", async () => {
    const fetched = vi.fn();
    vi.stubGlobal("fetch", fetched);
    await open("messages/state-filters");
    expect(screen.getByRole("heading", { name: "Messages" })).toBeInTheDocument();
    expect(screen.getByText("No LoyalFans creator linked yet")).toBeInTheDocument();
    expect(screen.getByTitle("Messages: Filters")).toHaveAttribute("src", "/loyalfans-mirror/pages/messages/state-filters.html");
    const { doc } = load("Messages: Filters", '<nav data-oi-nav>menu</nav><h1 title="@yourmodel">Your Model</h1>');
    await settled();
    expect(doc.querySelector("h1")!.outerHTML).toBe('<h1 title="@yourmodel">Your Model</h1>');
    expect(doc.defaultView!.getComputedStyle(doc.querySelector("nav")!).display).toBe("none");
    expect(fetched).not.toHaveBeenCalled();
    expect(await generateMetadata(props("messages/state-filters"))).toEqual({ title: { absolute: "Messages: Filters" } });
  });

  it("an app theme toggle re-keys the open frame, same document", async () => {
    document.documentElement.setAttribute("data-theme", "dark");
    await open("home");
    const { frame, doc } = load("Home", "<p>x</p>");
    expect([doc.documentElement.className, doc.body.className]).toEqual(["dark", "darkMode"]);
    await act(async () => { document.documentElement.setAttribute("data-theme", "light"); });
    await settled();
    expect(frame.contentDocument).toBe(doc);
    expect([doc.documentElement.className, doc.body.className]).toEqual(["", ""]);
  });

  it("a link in the frame moves the app router, keeping ?creator=", async () => {
    nav.search = "creator=B";
    await open("home");
    const { doc } = load("Home", '<a href="/loyalfans-manager/messages">go</a>');
    doc.querySelector("a")!.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, button: 0 }));
    expect(nav.push).toHaveBeenCalledWith("/loyalfans-manager/messages?creator=B");
  });

  it("a page we did not capture says only that it is not there yet, with no frame", async () => {
    const { container } = await open("notifications");
    expect(screen.getByRole("heading", { name: "Notifications" })).toBeInTheDocument();
    expect(screen.getByText("This page is not in LoyalFans Manager yet.")).toBeInTheDocument();
    expect(container.textContent).not.toContain(NOT_CAPTURED.get("notifications"));
    expect(container.querySelector("iframe")).toBeNull();
    expect(await generateMetadata(props("notifications"))).toEqual({ title: { absolute: "Notifications" } });
  });

  it.each(["home", "notifications"])("with the flag off %s is not available", async (id) => {
    flags = NO_FLAGS;
    const { container } = await open(id);
    expect(screen.getByText("LoyalFans Manager is not available.")).toBeInTheDocument();
    expect(container.querySelector("iframe")).toBeNull();
  });

  it("waits for the flags rather than flash not available", async () => {
    flags = undefined;
    const { container } = await open("home");
    expect(container.querySelectorAll("[data-loading]").length).toBeGreaterThan(0);
    expect(container.querySelector("iframe")).toBeNull();
  });

  it.each([["/of-manager/home", false], ["/of-manager/messages", true]])("a role granted only %s on a Messages deep link: frame %s", async (page, framed) => {
    granted = new Set([page]);
    const { container } = await open("messages/state-filters");
    expect(container.querySelector("iframe") !== null).toBe(framed);
    expect(screen.queryByText("Your role does not allow this page") === null).toBe(framed);
  });

  it("the bare settings page redirects, keeping ?creator=; an unknown page is a 404", async () => {
    await expect(Page(props("settings", "B"))).rejects.toThrow("NEXT_REDIRECT /loyalfans-manager/settings/profile?creator=B");
    for (const id of ["nope", "home/nope", "__proto__"]) {
      await expect(Page(props(id))).rejects.toThrow("NEXT_NOT_FOUND");
      expect(await generateMetadata(props(id))).toEqual({});
    }
  });
});
