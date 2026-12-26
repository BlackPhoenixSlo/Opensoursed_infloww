import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, renderHook, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { existsSync } from "node:fs";
import { join } from "node:path";

import { aiFixtureFetch, type AiOverrides } from "@/lib/fanvueAiFixtures";
import { MANAGER_AI_ROUTES, managerAiRoute } from "@/lib/fanvueAiRoutes";
import { controlReason, controlStatus, fanvueControl, type ControlId, type ControlStatus } from "@/lib/fanvueControls";
import { FanvueReadsProvider } from "@/lib/fanvueReads";
import { fixtureFanvueReads } from "@/lib/fanvueFixtures";
import { AUTOMATION_PAGES, findNavLink } from "@/lib/nav";
import type { AccountMeta } from "@/lib/relayTypes";
import { renderWithProviders } from "@/test-utils";

vi.mock("@/lib/plugins.generated.register", () => ({ PLUGINS: [] }));

const nav = vi.hoisted(() => ({ replace: vi.fn(), push: vi.fn(), back: vi.fn(), prefetch: vi.fn() }));
vi.mock("next/navigation", async () => {
  const { useSyncExternalStore } = await import("react");
  const subscribe = (cb: () => void) => {
    window.addEventListener("popstate", cb);
    return () => window.removeEventListener("popstate", cb);
  };
  return {
    usePathname: () => useSyncExternalStore(subscribe, () => window.location.pathname),
    useRouter: () => nav,
    useSearchParams: () => new URLSearchParams(useSyncExternalStore(subscribe, () => window.location.search)),
    notFound: () => {
      throw new Error("NEXT_NOT_FOUND");
    },
  };
});

vi.mock("@/components/shell/useFlags", () => ({ useFlags: () => withFlags({ fansly_manager: true, fanvue_manager: true }) }));

const A: AccountMeta = { id: "fv-a", nickname: "Creator A", platform: "fanvue", has_session: true, is_active: true, proxy_down: false };
let roster: AccountMeta[] = [A];
vi.mock("@/hooks/useAccounts", () => ({
  useAccounts: () => ({ isSuccess: true, data: { accounts: roster } }),
  useActiveAccounts: () => roster,
}));
let granted: Set<string> | null = null;
let chatter = false;
vi.mock("@/components/shell/useGrantedPages", () => ({ useGrantedPages: () => granted }));
vi.mock("@/components/shell/useIsChatterOnly", () => ({ useIsChatterOnly: () => chatter }));
vi.mock("@/components/ui/AccountAvatarPicture", () => ({ AccountAvatarPicture: () => null }));

const force = vi.hoisted(() => ({ row: null as { id: string; st: unknown } | null }));
vi.mock("@/lib/fanvueControls", async (orig) => {
  const m = await orig<typeof import("@/lib/fanvueControls")>();
  return { ...m, fanvueControl: (id: ControlId) => (force.row?.id === id ? force.row.st as ControlStatus : m.fanvueControl(id)) };
});

import Layout from "@/app/fanvue-manager/layout";
import Page from "@/app/fanvue-manager/[section]/[[...path]]/page";
import { useAutomationCreator } from "@/components/automations/automationPage";
import { withFlags } from "@/test-support/flags";

const PAGES = AUTOMATION_PAGES;
const MODE_URL = "/admin/full-ai/mode?account_id=fv-a";

let ai: ReturnType<typeof aiFixtureFetch>;
function stubAi(overrides: AiOverrides = {}) {
  ai = aiFixtureFetch(overrides);
  vi.stubGlobal("fetch", vi.fn(ai.fetch));
}
beforeEach(() => {
  granted = null;
  chatter = false;
  roster = [A];
  force.row = null;
  vi.stubGlobal("IntersectionObserver", class { observe() {} unobserve() {} disconnect() {} });
  vi.stubGlobal("matchMedia", (q: string) => ({ matches: true, media: q, addEventListener: () => {}, removeEventListener: () => {} }));
  stubAi();
});
afterEach(() => {
  expect(ai.outside).toEqual([]);
  cleanup();
  vi.unstubAllGlobals();
});

async function open(url: string) {
  window.history.replaceState(null, "", url);
  const u = new URL(url, window.location.origin);
  const [section, ...path] = u.pathname.split("/").slice(2);
  const page = await Page({ params: Promise.resolve({ section, path }), searchParams: Promise.resolve(Object.fromEntries(u.searchParams)) });
  renderWithProviders(<FanvueReadsProvider factory={() => fixtureFanvueReads()}><Layout>{page}</Layout></FanvueReadsProvider>);
}

const card = () => screen.getByRole("heading", { name: "Full AI and automations" }).closest("section")!;
const badge = () => card().querySelector('[data-oi-control="/home#full-ai-mode"]');
const modeCalls = () => ai.calls.filter((c) => c.key === "fullAiMode");

describe("Home: Full AI mode badge", () => {
  it.each([
    ["off", "Off"],
    ["shadow", "Shadow (records only)"],
    ["live", "Live"],
  ])("mode %s reads our relay and shows %o, read-only", async (mode, label) => {
    stubAi({ fullAiMode: { body: { mode, off_switch: false, blockers: [] } } });
    await open("/fanvue-manager/home?creator=fv-a");
    await waitFor(() => expect(badge()).toHaveTextContent(label));
    expect(badge()).not.toHaveAttribute("aria-disabled");
    expect(badge()!.closest("button, a, input, [role=button], [role=switch]")).toBeNull();
    expect(modeCalls().map((c) => [c.method, c.url])).toEqual([["GET", MODE_URL]]);
  });

  it("a failed read shows the reason and Retry reads it again", async () => {
    stubAi({ fullAiMode: { status: 500, detail: "boom" } });
    await open("/fanvue-manager/home?creator=fv-a");
    const retry = await within(card()).findByRole("button", { name: "Retry" }, { timeout: 5000 });
    expect(within(card()).getByText("Couldn't load the Full AI mode.")).toBeInTheDocument();
    const before = modeCalls().length;
    await userEvent.click(retry);
    await waitFor(() => expect(modeCalls().length).toBeGreaterThan(before));
  });

  it("a chatter without Full AI Chat gets no badge and no mode read, only the pages their role grants", async () => {
    chatter = true;
    granted = new Set(["/of-manager/home", "/growth/auto-mass"]);
    await open("/fanvue-manager/home?creator=fv-a");
    await within(card()).findByRole("link", { name: "Auto Mass" });
    expect(within(card()).getAllByRole("link").map((a) => a.textContent)).toEqual(["Auto Mass"]);
    expect(badge()).toBeNull();
    expect(modeCalls()).toEqual([]);
  });
});

describe("links to our existing Full AI and automation pages", () => {
  it("each opens the in-app page for this Creator and carries its wired nav# row", async () => {
    await open("/fanvue-manager/home?creator=fv-a");
    const links = await within(card()).findAllByRole("link");
    expect(links.map((a) => a.getAttribute("href"))).toEqual(PAGES.map((p) => `${p}?creator=fv-a`));
    for (const [i, p] of PAGES.entries()) {
      expect(links[i]).toHaveTextContent(findNavLink(p)!.label);
      expect(links[i]).toHaveAttribute("data-oi-control", `nav#${p}`);
      expect(links[i]).not.toHaveAttribute("aria-disabled");
      expect(fanvueControl(`nav#${p}` as ControlId)).toEqual({ status: "wired" });
      expect(existsSync(join(__dirname, "../../app", p, "page.tsx")), p).toBe(true);
    }
  });

  it("a page that cannot pick a Fanvue Creator is greyed Not wired, park relay, with the reason and no href", async () => {
    const st = controlStatus({
      id: "nav#/growth/auto-story", page: "nav", label: "Auto Story",
      backs: { unrouted: "/growth/auto-story", why: "the page cannot pick a Fanvue Creator yet" },
    });
    expect(st).toMatchObject({ status: "greyed", kind: "not_wired", park: "relay" });
    force.row = { id: "nav#/growth/auto-story", st };
    await open("/fanvue-manager/home?creator=fv-a");
    const grey = await within(card()).findByText("Auto Story");
    expect(grey.tagName).toBe("SPAN");
    expect(grey).not.toHaveAttribute("href");
    expect(grey).toHaveAttribute("aria-disabled", "true");
    expect(grey).toHaveAttribute("data-oi-reason", controlReason(st));
    expect(controlReason(st)).toMatch(/cannot pick a Fanvue Creator/);
    expect(within(card()).getAllByRole("link")).toHaveLength(PAGES.length - 1);
  });

  it("the My Automations nav entry has a wired nav# row and opens the same links, without the badge", async () => {
    const entry = findNavLink("/fanvue-manager/automations")!;
    expect(entry).toMatchObject({ label: "My Automations", control: "nav#/automations", anyOf: AUTOMATION_PAGES });
    expect(entry.permission).toBeUndefined();
    expect(fanvueControl("nav#/automations")).toEqual({ status: "wired" });
    await open("/fanvue-manager/automations?creator=fv-a");
    const links = await within(card()).findAllByRole("link");
    expect(links.map((a) => a.getAttribute("href"))).toEqual(PAGES.map((p) => `${p}?creator=fv-a`));
    expect(badge()).toBeNull();
    expect(modeCalls()).toEqual([]);
  });
});

describe("My Automations follows the visible child links", () => {
  it("a chatter granted only Full AI Chat (owner-only page) gets the denied panel on the direct route", async () => {
    chatter = true;
    granted = new Set(["/of-manager/home", "/full-ai-chatter"]);
    await open("/fanvue-manager/automations?creator=fv-a");
    expect(await screen.findByText(/Your role does not allow this page/)).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Full AI and automations" })).toBeNull();
    expect(screen.queryByRole("link", { name: "Full AI Chat" })).toBeNull();
  });

  it("a chatter granted Auto Mass opens the hub with only Auto Mass", async () => {
    chatter = true;
    granted = new Set(["/growth/auto-mass"]);
    await open("/fanvue-manager/automations?creator=fv-a");
    const links = await within(card()).findAllByRole("link");
    expect(links.map((a) => a.getAttribute("href"))).toEqual(["/growth/auto-mass?creator=fv-a"]);
  });
});

describe("mixed-platform roster: each destination picks the Fanvue Creator the link carries", () => {
  it("every link's ?creator= selects that Creator in the destination's picker, which still lists every Platform", async () => {
    const B: AccountMeta = { ...A, id: "fv-b", nickname: "Creator B" };
    roster = [
      { ...A, id: "of-1", nickname: "OnlyFans one", platform: "onlyfans" },
      A,
      { ...A, id: "fy-1", nickname: "Fansly one", platform: "fansly" },
      B,
    ];
    await open("/fanvue-manager/home?creator=fv-b");
    const hrefs = (await within(card()).findAllByRole("link")).map((a) => a.getAttribute("href")!);
    expect(hrefs).toEqual(PAGES.map((p) => `${p}?creator=fv-b`));
    cleanup();
    for (const href of hrefs) {
      window.history.replaceState(null, "", href);
      const { result, unmount } = renderHook(() => useAutomationCreator());
      expect(result.current.accountId, href).toBe("fv-b");
      expect(result.current.creators.accounts.map((a) => a.id)).toEqual(["of-1", "fv-a", "fy-1", "fv-b"]);
      unmount();
    }
  });
});

describe("allow-list: the Full AI mode read", () => {
  it.each([
    ["GET", MODE_URL, true],
    ["GET", "/admin/full-ai/mode", true],
    ["PUT", "/admin/full-ai/mode", false],
    ["GET", "/admin/full-ai/mode/extra", false],
    ["GET", "https://elsewhere.example/admin/full-ai/mode?account_id=fv-a", false],
  ])("%s %s → %s", (method, url, ok) => {
    expect(managerAiRoute(method, url)).toBe(ok ? MANAGER_AI_ROUTES.fullAiMode[0] : null);
  });
});
