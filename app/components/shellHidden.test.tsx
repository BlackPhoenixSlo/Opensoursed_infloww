import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useRef, type ReactElement } from "react";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { renderToString } from "react-dom/server";
import { QueryClientProvider } from "@tanstack/react-query";

let mockQuery = "";
vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), back: vi.fn(), push: vi.fn(), prefetch: vi.fn() }),
  useSearchParams: () => new URLSearchParams(mockQuery),
  usePathname: () => "/settings/about",
}));
let user: { user_id?: string; username: string; created_at?: string | null } | null = null;
const register = vi.fn(async () => {});
const clearUserLocally = vi.fn();
vi.mock("@/contexts/UserContext", () => ({
  useUser: () => ({ user, register, clearUserLocally, logout: vi.fn() }),
  useOptionalUser: () => null,
}));
const chatterLogin = vi.fn(async () => {});
const chatterRegister = vi.fn(async () => {});
vi.mock("@/contexts/ChatterContext", () => ({
  useChatter: () => ({ chatter: null, login: chatterLogin, register: chatterRegister, logout: vi.fn() }),
  useOptionalChatter: () => null,
}));
vi.mock("@/lib/appliedSettings", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/appliedSettings")>()),
  useAppliedSettingsAfterMount: () => ({ settings: { preferences: {} }, failed: false }),
}));
vi.mock("@/lib/events", () => ({ eventBus: { setScope: vi.fn(), on: () => () => {}, onStateChange: () => () => {}, onStreamState: () => () => {} } }));

import { jsonRes, makeTestQueryClient, renderWithProviders, settled } from "@/test-utils";
import { ScopeOverride, ScopeProvider } from "@/contexts/ScopeContext";
import { OpenInNewWindowMenu } from "@/components/chat/OpenInNewWindowMenu";
import Landing from "@/components/auth/Landing";
import ChatterLogin from "@/components/auth/ChatterLogin";
import { EmployeeFormModal } from "@/components/employees/EmployeeModals";
import BillingTab, { WALLETS } from "@/components/settings/BillingTab";
import { FreeTrialExpiredModal } from "@/components/shell/FreeTrial";
import { AvatarMenu } from "@/components/shell/TopBar";
import SettingsShell from "@/components/settings/SettingsShell";
import AboutTab from "@/components/settings/AboutTab";
import { bindGoLiveWindow, DOWNLOAD_APP, GO_LIVE_PAGE, useOfGoLiveWindow, WEB_HINT } from "@/lib/ofMirrorGoLiveWindow";
import { capture } from "@/lib/ofMirrorData.fixtures";
import type { PermissionRole } from "@/components/settings/PermissionEditor";

function stubShell() {
  window.Capacitor = { isNativePlatform: () => true, getPlatform: () => "ios", Plugins: {} };
}

let fetchMock: ReturnType<typeof vi.fn>;
beforeEach(() => {
  fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    if (url === "/admin/chatters/invite" && init?.method === "POST") {
      return jsonRes({ token: "tok", expires_at: "2026-10-19T12:00:00Z", accept_path: "/chatter-login?token=tok" });
    }
    if (url.startsWith("/chatter/invite/")) return jsonRes({ username: "ownerone", expires_at: "2026-10-19T12:00:00Z", used: false });
    if (url === "/auth/sign-in" && init?.method === "POST") return jsonRes({ kind: "user" });
    if (url.includes("/api/of/live-window")) return jsonRes({ enabled: true });
    return jsonRes({}, 404);
  });
  vi.stubGlobal("fetch", fetchMock);
});

let serverHtml: HTMLElement | null = null;
afterEach(() => {
  cleanup();
  serverHtml?.remove();
  serverHtml = null;
  delete window.Capacitor;
  vi.unstubAllGlobals();
  mockQuery = "";
  user = null;
  register.mockClear();
  clearUserLocally.mockClear();
  chatterLogin.mockClear();
  chatterRegister.mockClear();
});

const fetched = () => fetchMock.mock.calls.map(([url, init]) => `${(init as RequestInit | undefined)?.method ?? "GET"} ${url}`);
const fetchedTo = (path: string) => fetched().filter((c) => c.includes(path));
const downloadLinks = () => document.querySelectorAll('a[href="/download"]');

async function serverRenderThenHydrate(ui: ReactElement) {
  const client = makeTestQueryClient();
  const wrap = <QueryClientProvider client={client}>{ui}</QueryClientProvider>;
  const container = serverHtml = document.createElement("div");
  container.innerHTML = renderToString(wrap);
  const server = container.cloneNode(true) as HTMLElement;
  document.body.appendChild(container);
  const consoleError = vi.spyOn(console, "error").mockImplementation(() => {});
  const recovered = vi.fn();
  try {
    await act(async () => { render(wrap, { container, hydrate: true, onRecoverableError: recovered }); });
    expect(recovered).not.toHaveBeenCalled();
    expect(consoleError).not.toHaveBeenCalled();
  } finally {
    consoleError.mockRestore();
  }
  return server;
}

function fillCredentials() {
  fireEvent.change(document.querySelector('input[autocomplete="username"]')!, { target: { value: "ann" } });
  fireEvent.change(document.querySelector('input[type="password"]')!, { target: { value: "secret-pw" } });
}

describe("Landing at /login?mode=register", () => {
  beforeEach(() => { mockQuery = "mode=register"; });

  it("in the shell: sign-in with no Register form, toggle or download link, and submit signs in", async () => {
    stubShell();
    render(<Landing />);
    expect(screen.queryByRole("heading", { name: "Sign up" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Sign up" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Create account" })).toBeNull();
    expect(downloadLinks()).toHaveLength(0);
    fillCredentials();
    fireEvent.click(screen.getByRole("button", { name: "Login" }));
    await waitFor(() => expect(fetchedTo("/auth/sign-in")).toEqual(["POST /auth/sign-in"]));
    expect(register).not.toHaveBeenCalled();
    expect(fetchedTo("/auth/register")).toEqual([]);
  });

  it("in a browser: the server renders sign-in, hydration opens Register, and submit registers", async () => {
    const server = await serverRenderThenHydrate(<Landing />);
    expect(within(server).queryByRole("heading", { name: "Sign up" })).toBeNull();
    expect(server.querySelectorAll('a[href="/download"]')).toHaveLength(0);
    expect(screen.getByRole("heading", { name: "Sign up" })).toBeInTheDocument();
    expect(downloadLinks()).toHaveLength(1);
    fillCredentials();
    fireEvent.click(screen.getByRole("checkbox"));
    fireEvent.click(screen.getByRole("button", { name: "Create account" }));
    await waitFor(() => expect(register).toHaveBeenCalledWith("ann", "secret-pw"));
    expect(fetchedTo("/auth/sign-in")).toEqual([]);
  });

  it("in a browser at plain /login: the Sign up toggle is there", () => {
    mockQuery = "";
    render(<Landing />);
    expect(screen.getByRole("button", { name: "Sign up" })).toBeInTheDocument();
  });
});

describe("ChatterLogin with an invite token", () => {
  beforeEach(() => { mockQuery = "token=proof"; });

  it("in the shell: sign-in plus the browser note, no Accept invite, no desktop link, submit logs in", async () => {
    stubShell();
    renderWithProviders(<ChatterLogin />);
    expect(screen.getByText("To join, open this invite link in a browser.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Accept invite/ })).toBeNull();
    expect(screen.queryByRole("link", { name: /Get the desktop app/ })).toBeNull();
    expect(downloadLinks()).toHaveLength(0);
    fillCredentials();
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    await waitFor(() => expect(chatterLogin).toHaveBeenCalledWith("ann", "secret-pw"));
    expect(chatterRegister).not.toHaveBeenCalled();
    await settled();
    expect(fetchedTo("/chatter/invite/")).toEqual([]);
  });

  it("in a browser: the server HTML has no browser note, hydration shows Accept invite and the desktop link, submit registers", async () => {
    const server = await serverRenderThenHydrate(<ChatterLogin />);
    expect(server.textContent).not.toContain("open this invite link in a browser");
    expect(screen.queryByText("To join, open this invite link in a browser.")).toBeNull();
    await waitFor(() => expect(fetchedTo("/chatter/invite/")).toEqual(["GET /chatter/invite/proof"]));
    expect(screen.getByRole("link", { name: /Get the desktop app/ })).toBeInTheDocument();
    fillCredentials();
    fireEvent.click(screen.getByRole("button", { name: /Accept invite/ }));
    await waitFor(() => expect(chatterRegister).toHaveBeenCalledWith("ann", "secret-pw", "proof", undefined));
    expect(chatterLogin).not.toHaveBeenCalled();
  });
});

describe("Employee editor (Add employee)", () => {
  const ROLES: PermissionRole[] = [{ id: "chatter", name: "Chatter", description: "", permissions: {}, scope: "self" }];
  const open = () => renderWithProviders(
    <EmployeeFormModal roles={ROLES} creators={[]} groups={[]} onClose={() => {}} />,
  );

  it("in the shell: no Create login, and the default submit builds the invite request", async () => {
    stubShell();
    open();
    expect(screen.queryByRole("radio", { name: "Create login" })).toBeNull();
    expect(screen.queryByLabelText(/^Password/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Create invite link" }));
    await screen.findByRole("textbox", { name: "Invite link" });
    expect(fetched()).toEqual(["POST /admin/chatters/invite"]);
  });

  it("in a browser: hydrating the server HTML makes Create login the default", async () => {
    await serverRenderThenHydrate(<EmployeeFormModal roles={ROLES} creators={[]} groups={[]} onClose={() => {}} />);
    expect(screen.getByRole("radio", { name: "Create login" })).toHaveAttribute("aria-checked", "true");
    expect(screen.getByRole("button", { name: "Add employee" })).toBeInTheDocument();
  });
});

describe("BillingTab", () => {
  it("in the shell: no tip and no wallets", () => {
    stubShell();
    renderWithProviders(<BillingTab />);
    expect(screen.queryByRole("heading", { name: "Support (optional)" })).toBeNull();
    expect(screen.queryByRole("link", { name: "jackbase.me/tip" })).toBeNull();
    for (const w of WALLETS) expect(screen.queryByText(w.address)).toBeNull();
  });

  it("in a browser: the tip and wallets", () => {
    renderWithProviders(<BillingTab />);
    expect(screen.getByRole("heading", { name: "Support (optional)" })).toBeInTheDocument();
    for (const w of WALLETS) expect(screen.getByText(w.address)).toBeInTheDocument();
  });
});

describe("FreeTrial expired", () => {
  beforeEach(() => { user = { user_id: "u1", username: "owner", created_at: new Date(Date.now() - 8 * 86_400_000).toISOString() }; });

  it("in the shell: no dialog, no buy", () => {
    stubShell();
    renderWithProviders(<FreeTrialExpiredModal />);
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.queryByRole("button", { name: "Buy now" })).toBeNull();
  });

  it("in a browser: the dialog with Buy now", async () => {
    renderWithProviders(<FreeTrialExpiredModal />);
    expect(await screen.findByRole("dialog", { name: "Free trial exceeded" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Buy now" })).toBeInTheDocument();
  });
});

describe("Desktop download links", () => {
  const cases: Array<[string, () => void]> = [
    ["TopBar menu", () => {
      user = { username: "owner" };
      render(<AvatarMenu />);
      fireEvent.click(screen.getByRole("button", { name: "Account menu" }));
    }],
    ["SettingsShell", () => { renderWithProviders(<SettingsShell><p>panel</p></SettingsShell>); }],
    ["AboutTab", () => { renderWithProviders(<AboutTab />); }],
  ];

  it.each(cases)("%s in the shell: none", (_, show) => {
    stubShell();
    show();
    expect(downloadLinks()).toHaveLength(0);
  });

  it.each(cases)("%s in a browser: one", (_, show) => {
    show();
    expect(downloadLinks()).toHaveLength(1);
  });
});

describe("Go live window binding", () => {
  const start = (doc: Document) => doc.querySelector<HTMLButtonElement>(".b-streaming__btn-start")!;
  const status = (doc: Document) => doc.querySelector(".b-stream-status-connect")!.textContent!.trim();
  const load = () => {
    const doc = document.implementation.createHTMLDocument();
    doc.documentElement.innerHTML = capture(GO_LIVE_PAGE);
    return doc;
  };

  it("in the shell: the web hint, no download text, disabled, and a click never downloads", () => {
    const doc = load();
    const download = vi.fn();
    bindGoLiveWindow(doc, { desktop: false, shell: true, accountId: "1001", download });
    const b = start(doc);
    expect(b.textContent).not.toContain(DOWNLOAD_APP);
    expect(b.disabled).toBe(true);
    expect(status(doc)).toBe(WEB_HINT);
    b.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }));
    expect(download).not.toHaveBeenCalled();
  });

  it("in a browser: Download the app, enabled, a click downloads", () => {
    const doc = load();
    const download = vi.fn();
    bindGoLiveWindow(doc, { desktop: false, shell: false, accountId: "1001", download });
    const b = start(doc);
    expect(b.textContent!.trim()).toBe(DOWNLOAD_APP);
    expect(b.disabled).toBe(false);
    b.click();
    expect(download).toHaveBeenCalledTimes(1);
  });
});

describe("Go live window hook", () => {
  function GoLive() {
    const ref = useRef<HTMLIFrameElement>(null);
    useOfGoLiveWindow(ref, `/of-mirror/pages/${GO_LIVE_PAGE}.html`);
    return <iframe ref={ref} title="Go live" />;
  }
  async function mount() {
    const openSpy = vi.fn();
    vi.stubGlobal("open", openSpy);
    renderWithProviders(<ScopeProvider><ScopeOverride accountId="1001"><GoLive /></ScopeOverride></ScopeProvider>);
    const doc = screen.getByTitle<HTMLIFrameElement>("Go live").contentDocument!;
    doc.documentElement.innerHTML = capture(GO_LIVE_PAGE);
    const b = doc.querySelector<HTMLButtonElement>(".b-streaming__btn-start")!;
    await waitFor(() => expect(b).toHaveAttribute("data-oi-wired"));
    return { b, openSpy };
  }

  it("in the shell: the iframe button is disabled with no download text, and a click never downloads", async () => {
    stubShell();
    const { b, openSpy } = await mount();
    expect(b.textContent).not.toContain(DOWNLOAD_APP);
    expect(b.disabled).toBe(true);
    b.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }));
    expect(openSpy).not.toHaveBeenCalled();
  });

  it("in a browser: Download the app, and a click downloads", async () => {
    const { b, openSpy } = await mount();
    expect(b.textContent!.trim()).toBe(DOWNLOAD_APP);
    b.click();
    expect(openSpy).toHaveBeenCalledWith("/download", "_blank", "noopener");
  });
});

describe("OpenInNewWindowMenu", () => {
  function contextMenu() {
    render(
      <OpenInNewWindowMenu href="/messages-pro/300/555">
        <span>Ann</span>
      </OpenInNewWindowMenu>,
    );
    fireEvent.contextMenu(screen.getByText("Ann"));
  }

  it("offers no new window in the shell: only its children", () => {
    stubShell();
    contextMenu();
    expect(screen.getByText("Ann")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Open in a new window" })).toBeNull();
  });

  it("offers it in a browser", () => {
    contextMenu();
    expect(screen.getByRole("button", { name: "Open in a new window" })).toBeInTheDocument();
  });
});
