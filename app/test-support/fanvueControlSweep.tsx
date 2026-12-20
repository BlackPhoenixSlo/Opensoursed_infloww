import { act, cleanup } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactElement } from "react";
import { describe, expect, it, vi } from "vitest";

import Layout from "@/app/fanvue-manager/layout";
import Page from "@/app/fanvue-manager/[section]/[[...path]]/page";
import { NOTE_MS } from "@/components/chat/NotWired";
import Sidebar from "@/components/shell/Sidebar";
import { PERF_INGEST, aiFixtureFetch } from "@/lib/fanvueAiFixtures";
import {
  FANVUE_CONTROLS, controlStatus, greyOf, refusalText, type ControlRow, type ControlStatus,
} from "@/lib/fanvueControls";
import { fixtureFanvueReads, type FixtureOverrides, type FixtureState } from "@/lib/fanvueFixtures";
import chats from "@/lib/fanvue/fixtures/chats.json";
import lists from "@/lib/fanvue/fixtures/lists.json";
import {
  INVENTORY, fanvueRouteOf, hubChildren, inventoryRow, landsOn, pathOf, rendersPage, type InventoryRow,
} from "@/lib/fanvueManagerRoute";
import { FANVUE_NAV, isGroup } from "@/lib/nav";
import { FanvueReadsProvider, type FanvueReads, type ReadName } from "@/lib/fanvueReads";
import { directPortalOwner } from "@/hooks/usePopupDismiss";
import { renderWithProviders } from "@/test-utils";

import { INSIGHTS_TABS } from "@/components/fanvue-manager/insightsView";

const sweepNav = vi.hoisted(() => {
  const go = (write: "replaceState" | "pushState") => (url: string) => {
    window.history[write](null, "", url);
    window.dispatchEvent(new PopStateEvent("popstate"));
  };
  return { replace: vi.fn(go("replaceState")), push: vi.fn(go("pushState")), back: vi.fn(), forward: vi.fn(), refresh: vi.fn(), prefetch: vi.fn() };
});
vi.mock("next/navigation", async () => {
  const { useSyncExternalStore } = await import("react");
  const subscribe = (cb: () => void) => {
    window.addEventListener("popstate", cb);
    return () => window.removeEventListener("popstate", cb);
  };
  return {
    usePathname: () => useSyncExternalStore(subscribe, () => window.location.pathname),
    useRouter: () => sweepNav,
    useSearchParams: () => new URLSearchParams(useSyncExternalStore(subscribe, () => window.location.search)),
    useParams: () => ({}),
    notFound: () => {
      throw new Error("NEXT_NOT_FOUND");
    },
    redirect: (to: string) => {
      throw new Error(`NEXT_REDIRECT ${to}`);
    },
  };
});
vi.mock("@/components/shell/useFlags", () => ({ useFlags: () => ({ fansly_manager: true, fanvue_manager: true, leak_tracker: false }) }));
vi.mock("@/hooks/useAccounts", async () => {
  const { FIXTURE_ACCOUNT: A } = await import("@/lib/fanvueFixtures");
  return { useAccounts: () => ({ isSuccess: true, data: { accounts: [A] } }), useActiveAccounts: () => [A] };
});
vi.mock("@/components/shell/useGrantedPages", () => ({ useGrantedPages: () => null }));
vi.mock("@/contexts/EmployeeContext", () => ({ useEmployee: () => ({ current: null }) }));
vi.mock("@/components/shell/useIsChatterOnly", () => ({ useIsChatterOnly: () => false }));
vi.mock("@/components/ui/AccountAvatarPicture", () => ({ AccountAvatarPicture: () => null }));
vi.mock("@/components/fanvue-manager/chatRead", async (orig) => ({
  ...(await orig<typeof import("@/components/fanvue-manager/chatRead")>()),
  markFanvueChat: () => Promise.resolve(),
}));

export type SweepState = "loaded" | "empty" | "error" | "loading" | "lacks" | "reauth";
export type Viewport = "desktop" | "phone";
export const PROBLEMS = [
  "unmarked", "unknown-id", "hidden-rendered", "greyed-unmarked", "greyed-disabled", "wired-greyed",
  "lacks-reason-mismatch", "dead-link", "fetch", "stale-row", "dead-disclosure",
] as const;
export type Problem = (typeof PROBLEMS)[number];
export type Finding = { page: string; state: SweepState | "all"; viewport: Viewport | "all"; element: string; problem: Problem; detail?: string };

export type SweepRoute = {
  key: string;
  urls: readonly string[];
  pages: readonly string[];
  navRows?: readonly string[];
  read: boolean;
  render?: (url: string, reads: FanvueReads) => Promise<ReactElement> | ReactElement;
  scope?: (el: Element) => boolean;
};

export type SweepRun = { findings: Finding[]; seen: Set<string>; called: Map<string, Set<ReadName>> };

const seenKey = (url: string, id: string) => `${url} ${id}`;

const BASE = "/fanvue-manager";
export const LACKS_TEXT = "platform_lacks:sweep_probe";
const READ_NAMES = Object.keys(fixtureFanvueReads()) as ReadName[];
const STATE_OVERRIDE: Record<Exclude<SweepState, "loaded">, FixtureState> = {
  empty: "empty", error: "error", loading: "loading", lacks: { lacks: LACKS_TEXT.slice("platform_lacks:".length) }, reauth: "relink",
};

export function readsFor(state: SweepState): FanvueReads {
  if (state === "loaded") return fixtureFanvueReads();
  const o = STATE_OVERRIDE[state];
  return fixtureFanvueReads(Object.fromEntries(READ_NAMES.map((n) => [n, o])) as FixtureOverrides);
}

export const RUNS: readonly (readonly [SweepState, Viewport])[] = [
  ["loaded", "desktop"], ["empty", "desktop"], ["error", "desktop"], ["loading", "desktop"],
  ["lacks", "desktop"], ["reauth", "desktop"], ["loaded", "phone"],
];
const NON_READ_RUNS = RUNS.filter(([s]) => s === "loaded");

const ROWS_BY_ID = new Map<string, ControlRow>(FANVUE_CONTROLS.map((r) => [r.id, r]));
const routePath = (page: string) => page.split("?")[0];
const listId = (type: string) => String(lists.list.find((l) => l.type === type)!.id);
const PLACEHOLDERS: Record<string, string> = {
  "{chatUuid}": String(chats.list[0].withUser.id), "{postUuid}": "post-1", "{storyUuid}": "story-1", "{mediaUuid}": "media-1",
  "{uuid}": listId("custom"), "{smartList}": listId("smart"), "{automatedMessage}": "welcome-1", "{id}": "1", "{isoDay}": "2026-11-17",
  "{type}": "all",
};

function fill(page: string): string {
  const url = page.replace(/\{[^}]+\}/g, (p) => {
    const v = PLACEHOLDERS[p];
    if (v === undefined) throw new Error(`sweep: no fixture value for ${p} in ${page}`);
    return v;
  });
  return `${BASE}${url}`;
}

const featurePages: string[] = [...new Set(FANVUE_CONTROLS.map((r) => r.page))].filter((p) => p !== "nav" && p !== "shell");
const ROUTE_PAGES = FANVUE_CONTROLS.filter((r) => r.page === "nav").map((r) => r.id.slice("nav#".length));
const VIEWS: Record<string, readonly string[]> = {
  "/insights": INSIGHTS_TABS.map((t) => `/insights?tab=${t}`),
  "/queue": ["/queue?month=2026-11"],
};
const SIDEBAR_ROWS: string[] = FANVUE_NAV.flatMap((n) => (isGroup(n) ? n.children : [])).flatMap((l) => l.control ?? []);
const HUB_ROWS: Record<string, readonly string[]> = {
  "/automations": FANVUE_CONTROLS.filter((r) => "ours" in r && !SIDEBAR_ROWS.includes(r.id)).map((r) => r.id),
  "/insights": ["nav#/insights/top-spenders"],
};
const childRows = (hub: string) => hubChildren(hub)
  .filter((c) => controlStatus(ROWS_BY_ID.get(`nav#${c.pattern}`)!).status === "greyed" || landsOn(c.pattern))
  .map((c) => `nav#${c.pattern}`);

const SIDEBAR_ROUTE: SweepRoute = {
  key: "sidebar",
  urls: [`${BASE}/home`],
  pages: [],
  navRows: SIDEBAR_ROWS,
  read: false,
  render: () => <Sidebar />,
  scope: (el) => !!el.closest(`a[href^="${BASE}/"]`),
};

const SWEPT = INVENTORY.filter((r) => !r.pattern.includes("?") && rendersPage(r));

export const SWEEP_ROUTES: readonly SweepRoute[] = [...SWEPT.map((row) => {
  const route = row.pattern;
  const pages = [...new Set([...ROUTE_PAGES, ...featurePages])].filter((pg) => routePath(pg) === route);
  const navRow = ROWS_BY_ID.get(`nav#${route}`);
  const subViews = pages.filter((pg) => pg !== route && !featurePages.includes(pg)).map((pg) => `nav#${pg}`);
  return {
    key: `${BASE}${route}`,
    urls: [...(VIEWS[route] ?? [pathOf(row).slice(BASE.length)]), ...pages.filter((pg) => pg !== route && featurePages.includes(pg))].map(fill),
    pages,
    navRows: [...subViews, ...(HUB_ROWS[route] ?? []), ...(row.kind === "hub" ? childRows(route) : []), ...(row.hub ? [`nav#${row.hub}`] : [])],
    read: (row.kind === "tracer" || row.kind === "read") && Array.isArray(navRow?.backs),
  };
}), SIDEBAR_ROUTE];

type PageRow = Pick<InventoryRow, "kind"> & { pattern: string };

export function pageSetProblems(
  routes: readonly Pick<SweepRoute, "pages">[] = SWEEP_ROUTES,
  rows: readonly ControlRow[] = FANVUE_CONTROLS,
  registry: readonly PageRow[] = INVENTORY,
): string[] {
  const swept = new Set<string>(routes.flatMap((r) => r.pages));
  const known = new Set<string>(registry.map((r) => r.pattern));
  const rendered = new Set<string>(registry.filter((r) => rendersPage(r)).map((r) => r.pattern));
  const table = new Set<string>(rows.flatMap((r) => {
    if (r.page === "shell") return [];
    if (r.page !== "nav") return [r.page];
    const route = r.id.slice("nav#".length);
    return "ours" in r && !known.has(route) ? [] : [route];
  }));
  const pages = new Set<string>(rows.flatMap((r) => (r.page === "nav" || r.page === "shell" ? [] : [r.page])));
  return [
    ...[...rendered].filter((p) => !swept.has(p)).map((p) => `registry page ${p} is not swept`),
    ...[...swept].filter((p) => !rendered.has(p)).map((p) => `swept page ${p} is not a rendered registry page`),
    ...[...table].filter((p) => !known.has(p)).map((p) => `Control table page ${p} is not in the registry`),
    ...[...known].filter((p) => !table.has(p)).map((p) => `registry page ${p} has no Control table row`),
    ...[...pages].filter((p) => known.has(p) && !rendered.has(p)).map((p) => `Control rows on ${p}, a page that never renders`),
  ];
}

async function renderRoute(url: string, reads: FanvueReads): Promise<ReactElement> {
  const u = new URL(url, window.location.origin);
  const [section, ...path] = u.pathname.split("/").slice(2);
  const page = await Page({ params: Promise.resolve({ section, path }), searchParams: Promise.resolve(Object.fromEntries(u.searchParams)) });
  return <FanvueReadsProvider factory={() => reads}><Layout>{page}</Layout></FanvueReadsProvider>;
}

const WIDTH: Record<Viewport, number> = { desktop: 1440, phone: 390 };

function matchMediaAt(width: number) {
  const matches = (q: string) => q.split(/\s+and\s+/).every((part) => {
    const m = /\((min|max)-width:\s*(\d+(?:\.\d+)?)px\)/.exec(part);
    if (!m) return false;
    return m[1] === "min" ? width >= Number(m[2]) : width <= Number(m[2]);
  });
  return (q: string) => ({
    matches: matches(q), media: q, onchange: null,
    addEventListener: () => {}, removeEventListener: () => {}, addListener: () => {}, removeListener: () => {}, dispatchEvent: () => false,
  });
}

const INTERACTIVE = [
  "a[href]", "button", "input:not([type=hidden])", "select", "textarea", "summary", "[contenteditable=true]", "[contenteditable='']",
  "[tabindex]:not([tabindex='-1'])",
  ...["button", "link", "tab", "menuitem", "menuitemcheckbox", "menuitemradio", "option", "switch", "checkbox", "radio", "combobox",
    "slider", "textbox", "searchbox"].map((r) => `[role=${r}]`),
].join(", ");
const HANDLERS = ["onClick", "onPointerDown", "onMouseDown", "onKeyDown", "onChange"];
const COMPOSITE = new Set(["combobox", "listbox", "menu", "menubar", "tablist", "radiogroup", "grid", "tree", "treegrid"]);

function reactProps(el: Element): Record<string, unknown> | null {
  const key = Object.keys(el).find((k) => k.startsWith("__reactProps$"));
  return key ? ((el as unknown as Record<string, Record<string, unknown>>)[key] ?? null) : null;
}

export function isInteractive(el: Element): boolean {
  if (el.hasAttribute("data-chart-hover")) return false;
  if (el.matches(INTERACTIVE)) return true;
  const props = reactProps(el);
  return !!props && HANDLERS.some((h) => typeof props[h] === "function");
}

const ID = "data-oi-control";

function logicalParent(el: Element): Element | null {
  return directPortalOwner(el) ?? el.parentElement;
}

function closestControl(el: Element | null): Element | null {
  let cur = el;
  const seen = new Set<Element>();
  while (cur && !seen.has(cur)) {
    seen.add(cur);
    if (cur.hasAttribute(ID)) return cur;
    cur = logicalParent(cur);
  }
  return null;
}

function inheritedFrom(el: Element): Element | null {
  const owner = closestControl(logicalParent(el));
  if (!owner) return null;
  if (owner.getAttribute("role") === "dialog") return owner;
  const composite = (u: Element | null) => COMPOSITE.has(u?.getAttribute("role") ?? "");
  if ((el.getAttribute("aria-controls") ?? "").split(/\s+/).some((id) => composite(document.getElementById(id)))) return owner;
  const seen = new Set<Element>();
  for (let u: Element | null = el; u && !seen.has(u); u = logicalParent(u)) {
    seen.add(u);
    if (composite(u) || (u.getAttribute("role") === "dialog" && directPortalOwner(u))) return owner;
    if (u === owner) break;
  }
  return null;
}

function describeEl(el: Element): string {
  const tag = el.tagName.toLowerCase();
  const role = el.getAttribute("role");
  const name = (el.getAttribute("aria-label") ?? el.textContent ?? "").trim().replace(/\s+/g, " ").slice(0, 40);
  const id = el.getAttribute(ID);
  return `${tag}${role ? `[role=${role}]` : ""}${name ? ` "${name}"` : ""}${id ? ` [${id}]` : ""}`;
}

function described(el: Element): Element[] {
  return (el.getAttribute("aria-describedby") ?? "").split(/\s+/).filter(Boolean)
    .flatMap((id) => document.getElementById(id) ?? []);
}

const description = (el: Element) => described(el).map((d) => d.textContent ?? "").join(" ").trim();

function linkProblem(el: Element, routeOf: typeof fanvueRouteOf): string | null {
  const raw = el.getAttribute("href") ?? "";
  if (!raw || raw.startsWith("#")) return `href "${raw}" goes nowhere`;
  const u = new URL(raw, window.location.href);
  if (u.origin !== window.location.origin) return `external href ${raw}`;
  if (u.pathname !== BASE && !u.pathname.startsWith(`${BASE}/`)) return null;
  const [section = "", ...path] = u.pathname.slice(BASE.length + 1).split("/");
  return routeOf(section, path, null) ? null : `no Manager page at ${u.pathname}`;
}

type Ctx = {
  page: string;
  state: SweepState;
  viewport: Viewport;
  route: SweepRoute;
  rowsById: ReadonlyMap<string, ControlRow>;
  status: (row: ControlRow) => ControlStatus;
  routeOf: typeof fanvueRouteOf;
  inScope: (el: Element) => boolean;
  findings: Map<string, Finding>;
  seen: Set<string>;
  called: ReadonlySet<ReadName>;
  names: Map<Element, string>;
  taken: Map<string, number>;
};

function nameOf(ctx: Ctx, el: Element | string): string {
  if (typeof el === "string") return el;
  const had = ctx.names.get(el);
  if (had) return had;
  const base = describeEl(el);
  const n = (ctx.taken.get(base) ?? 0) + 1;
  ctx.taken.set(base, n);
  const name = n === 1 ? base : `${base} #${n}`;
  ctx.names.set(el, name);
  return name;
}

function report(ctx: Ctx, el: Element | string, problem: Problem, detail?: string) {
  const element = nameOf(ctx, el);
  const key = `${problem}|${element}`;
  const had = ctx.findings.get(key);
  if (!had) ctx.findings.set(key, { page: ctx.page, state: ctx.state, viewport: ctx.viewport, element, problem, ...(detail ? { detail } : {}) });
  else if (detail && !had.detail?.split("; ").includes(detail)) had.detail = had.detail ? `${had.detail}; ${detail}` : detail;
}

function flagged(ctx: Ctx, el: Element): boolean {
  const name = ctx.names.get(el);
  return !!name && [...ctx.findings.values()].some((f) => f.element === name && f.problem !== "greyed-unmarked");
}

const LACKS_PREFIX = "platform_lacks:";

function refused(el: Element): boolean {
  return el.getAttribute("aria-disabled") === "true" || (el.getAttribute("data-oi-reason") ?? "").startsWith(LACKS_PREFIX);
}

const readsOf = (row: ControlRow): readonly ReadName[] | null =>
  Array.isArray(row.backs) && row.page !== "nav" && row.page !== "shell" ? row.backs : null;

function expectedGrey(ctx: Ctx, el: Element): { reason: string; text: string; lacksRule: boolean } | null {
  const row = ctx.rowsById.get(el.getAttribute(ID) ?? "");
  if (!row) return null;
  const st = ctx.status(row);
  const grey = greyOf(st);
  if (grey) return { ...grey, lacksRule: false };
  const reads = readsOf(row);
  const allRefused = ctx.state === "lacks" && !!reads && reads.every((n) => ctx.called.has(n));
  if (st.status === "wired" && (allRefused || (ctx.state === "lacks" && refused(el)))) return { reason: LACKS_TEXT, text: refusalText(LACKS_TEXT), lacksRule: true };
  return null;
}

function navLands(el: Element, id: string): boolean {
  if (el.getAttribute("aria-disabled") === "true") return true;
  const a = el.closest("a[href]") ?? el.querySelector("a[href]");
  if (!a) return false;
  const pattern = id.slice("nav#".length);
  const row = inventoryRow(pattern);
  const at = new URL(a.getAttribute("href") ?? "", window.location.href).pathname;
  return row ? at === fill(pathOf(row).slice(BASE.length)).split("?")[0] : at === `${BASE}${pattern}` || at === pattern;
}

function scan(ctx: Ctx) {
  const allowed = new Set(["nav", "shell", ...ctx.route.pages]);
  for (const el of document.body.querySelectorAll(`[${ID}]`)) {
    const id = el.getAttribute(ID) ?? "";
    if (!id.startsWith("nav#") || navLands(el, id)) ctx.seen.add(seenKey(ctx.page, id));
    const row = ctx.rowsById.get(id);
    if (!row || (!allowed.has(row.page) && !ctx.route.navRows?.includes(id))) {
      report(ctx, el, "unknown-id", row ? `row belongs to ${row.page}` : "no Control table row");
      continue;
    }
    const reads = VIEWS[row.page] && readsOf(row);
    if (reads && !reads.some((n) => ctx.called.has(n))) {
      report(ctx, el, "unknown-id", `none of its reads (${reads.join(", ")}) run on this view`);
      continue;
    }
    const st = ctx.status(row);
    if (st.status === "hidden") {
      report(ctx, el, "hidden-rendered", st.reason);
      continue;
    }
    const grey = expectedGrey(ctx, el);
    if (!grey) {
      if (el.getAttribute("aria-disabled") === "true") report(ctx, el, "wired-greyed", "aria-disabled on a wired row");
      continue;
    }
    const mismatch: Problem = grey.lacksRule && el.getAttribute("aria-disabled") === "true" ? "lacks-reason-mismatch" : "greyed-unmarked";
    if (el.matches(":disabled")) report(ctx, el, "greyed-disabled", "native disabled drops focus and the reason");
    if (el.getAttribute("aria-disabled") !== "true") report(ctx, el, "greyed-unmarked", "no aria-disabled");
    const code = el.getAttribute("data-oi-reason");
    if (code !== grey.reason) report(ctx, el, mismatch, `data-oi-reason ${JSON.stringify(code)}, want ${JSON.stringify(grey.reason)}`);
    const title = el.getAttribute("title");
    if (title !== grey.text) report(ctx, el, mismatch, `title ${JSON.stringify(title)}, want ${JSON.stringify(grey.text)}`);
    const desc = description(el);
    if (desc !== grey.text) report(ctx, el, mismatch, `accessible description ${JSON.stringify(desc)}, want ${JSON.stringify(grey.text)}`);
  }
  for (const el of document.body.querySelectorAll("*")) {
    if (!isInteractive(el) || !ctx.inScope(el)) continue;
    if (!el.hasAttribute(ID) && !inheritedFrom(el)) report(ctx, el, "unmarked", "no data-oi-control");
    if (el.matches("a[href]") && el.closest(`[${ID}]`)?.getAttribute("aria-disabled") !== "true") {
      const dead = linkProblem(el, ctx.routeOf);
      if (dead) report(ctx, el, "dead-link", dead);
    }
  }
}

const flush = () => act(() => new Promise<void>((r) => setTimeout(r, 0)));

async function settle(state: SweepState, busy: () => boolean) {
  for (let i = 0; i < 3; i++) await flush();
  if (state === "loading") return;
  for (let i = 0; i < 50 && busy(); i++) await flush();
  await flush();
}

async function underFakeTimers(work: Promise<void>) {
  let done = false;
  const settled = work.finally(() => { done = true; });
  for (let i = 0; i < 100 && !done; i++) await act(() => vi.advanceTimersByTimeAsync(0));
  await settled;
}

function freshNote(el: Element, text: string, before: ReadonlySet<Element>): boolean {
  const descs = described(el);
  return [...document.body.querySelectorAll("[role=status]")].some((n) =>
    !before.has(n) && n.textContent?.trim() === text && (el.contains(n) || descs.some((d) => d.nextElementSibling === n)));
}

function requestLabel(input: unknown, init?: RequestInit): string {
  try {
    const url = typeof input === "string" ? input : input instanceof URL ? input.href : input instanceof Request ? input.url : String(input);
    const method = init?.method ?? (input instanceof Request ? input.method : "GET");
    return `${method.toUpperCase()} ${url}`;
  } catch {
    return "(unreadable request)";
  }
}

const navCalls = () => sweepNav.push.mock.calls.length + sweepNav.replace.mock.calls.length + sweepNav.back.mock.calls.length
  + sweepNav.forward.mock.calls.length;

export async function sweepPage(route: SweepRoute, opts: {
  state: SweepState;
  viewport: Viewport;
  url?: string;
  reads?: FanvueReads;
  rows?: readonly ControlRow[];
  status?: (row: ControlRow) => ControlStatus;
  routeOf?: typeof fanvueRouteOf;
}): Promise<SweepRun> {
  const rowsById = opts.rows ? new Map(opts.rows.map((r) => [r.id, r])) : ROWS_BY_ID;
  const findings = new Map<string, Finding>();
  const seen = new Set<string>();
  const calledBy = new Map<string, Set<ReadName>>();
  const render = route.render ?? renderRoute;
  for (const url of opts.url ? [opts.url] : route.urls) {
    const called = new Set<ReadName>();
    calledBy.set(url, called);
    const ctx: Ctx = {
      page: url, state: opts.state, viewport: opts.viewport, route, rowsById,
      status: opts.status ?? ((r) => controlStatus(r)), routeOf: opts.routeOf ?? fanvueRouteOf,
      inScope: route.scope ?? (() => true), findings, seen, called, names: new Map(), taken: new Map(),
    };
    let acting = "(render)";
    let greyActive = false;
    const ai = aiFixtureFetch();
    vi.stubGlobal("fetch", (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
      if (String(input) === PERF_INGEST) return Promise.resolve(new Response(null, { status: 204 }));
      const label = requestLabel(input, init);
      if (greyActive) {
        report(ctx, acting, "fetch", `${label} during a greyed activation`);
        return Promise.reject(new Error(`sweep: greyed control fetched ${label}`));
      }
      const allowed = ai.calls.length;
      let res: Promise<Response>;
      try {
        res = ai.fetch(input, init);
      } catch (e) {
        res = Promise.reject(e);
      }
      if (ai.calls.length === allowed) report(ctx, acting, "fetch", label);
      return res;
    });
    vi.stubGlobal("matchMedia", matchMediaAt(WIDTH[opts.viewport]));
    vi.stubGlobal("IntersectionObserver", class { observe() {} unobserve() {} disconnect() {} takeRecords() { return []; } });
    if (!("ResizeObserver" in window)) vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
    window.history.replaceState(null, "", url);
    for (const fn of Object.values(sweepNav)) fn.mockClear();
    try {
      const base = opts.reads ?? readsFor(opts.state);
      const reads = Object.fromEntries(READ_NAMES.map((n) => [n, (...a: unknown[]) => {
        called.add(n);
        return (base[n] as (...b: unknown[]) => unknown)(...a);
      }])) as unknown as FanvueReads;
      const ui = await render(url, reads);
      const { queryClient } = renderWithProviders(ui);
      const busy = () => queryClient.isFetching() > 0;
      await settle(opts.state, busy);
      scan(ctx);
      const user = userEvent.setup({ pointerEventsCheck: 0, delay: null });
      const activated = new Set<Element>();

      const activate = async () => {
        for (const el of [...document.body.querySelectorAll<HTMLElement>(`[${ID}]`)]) {
          const grey = expectedGrey(ctx, el);
          if (!grey || activated.has(el) || !el.isConnected || el.matches(":disabled") || !ctx.inScope(el) || flagged(ctx, el)) continue;
          activated.add(el);
          const href = window.location.href;
          const navs = navCalls();
          acting = nameOf(ctx, el);
          vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
          greyActive = true;
          try {
            const key = el.matches(INTERACTIVE) ? el : el.querySelector<HTMLElement>(INTERACTIVE);
            const steps: [string, () => Promise<void>][] = [["click", () => user.click(el)]];
            if (key) {
              steps.push(["Enter", async () => {
                (document.activeElement as HTMLElement | null)?.blur();
                key.focus();
                await user.keyboard("{Enter}");
              }]);
            }
            for (const [how, step] of steps) {
              const before = new Set(document.body.querySelectorAll("[role=status]"));
              await underFakeTimers(step());
              if (!freshNote(el, grey.text, before)) report(ctx, el, "greyed-unmarked", `${how} shows no fresh note with the reason beside it`);
              await act(() => { vi.advanceTimersByTime(NOTE_MS); });
            }
          } finally {
            greyActive = false;
            vi.useRealTimers();
          }
          if (window.location.href !== href || navCalls() !== navs) report(ctx, el, "greyed-unmarked", "click or Enter navigated");
          acting = "(render)";
        }
      };
      await activate();

      const disclosures = () => [...document.body.querySelectorAll<HTMLElement>("[aria-haspopup]:not([aria-haspopup='false']), [aria-expanded='false']")]
        .filter((el) => ctx.inScope(el) && el.closest(`[${ID}]`)?.getAttribute("aria-disabled") !== "true");
      const open = async (depth: number, known: ReadonlySet<Element>) => {
        for (const el of disclosures().filter((d) => !known.has(d))) {
          if (!el.isConnected) continue;
          acting = nameOf(ctx, el);
          const before = new Set(disclosures());
          const html = document.body.innerHTML;
          await user.click(el);
          await settle(opts.state, busy);
          if (document.body.innerHTML === html) report(ctx, el, "dead-disclosure", "click changed nothing");
          scan(ctx);
          await activate();
          if (depth < 2) await open(depth + 1, before);
          await user.keyboard("{Escape}");
          await flush();
          acting = "(render)";
        }
      };
      await open(1, new Set());
    } finally {
      cleanup();
      vi.useRealTimers();
      vi.unstubAllGlobals();
      window.history.replaceState(null, "", "/");
    }
  }
  return { findings: [...findings.values()], seen, called: calledBy };
}

export function staleRows(route: SweepRoute, run: Pick<SweepRun, "seen" | "called">, opts: {
  rows?: readonly ControlRow[];
  status?: (row: ControlRow) => ControlStatus;
} = {}): Finding[] {
  const status = opts.status ?? ((r: ControlRow) => controlStatus(r));
  const stale = (page: string, r: ControlRow, detail: string): Finding =>
    ({ page, state: "all", viewport: "all", element: r.id, problem: "stale-row", detail });
  return (opts.rows ?? FANVUE_CONTROLS)
    .filter((r) => (route.pages.includes(r.page) || route.navRows?.includes(r.id)) && status(r).status !== "hidden")
    .flatMap((r) => {
      const views = VIEWS[r.page]?.map(fill).filter((u) => route.urls.includes(u));
      if (!views?.length) {
        return route.urls.some((u) => run.seen.has(seenKey(u, r.id))) ? [] : [stale(r.page, r, "row never rendered in any swept state")];
      }
      const reads = readsOf(r);
      const onView = reads ? views.filter((u) => reads.some((n) => run.called.get(u)?.has(n))) : views;
      return (onView.length ? onView : views).filter((u) => !run.seen.has(seenKey(u, r.id)))
        .map((u) => stale(u, r, "row never rendered on this view in any swept state"));
    });
}

export const formatFinding = (f: Finding) =>
  `${f.page} · ${f.state} · ${f.viewport} · ${f.element}: ${f.problem}${f.detail ? ` (${f.detail})` : ""}`;

export function sweepShard(k: number, n: number, routes: readonly SweepRoute[] = SWEEP_ROUTES) {
  const mine = routes.filter((_, i) => i % n === k);
  for (const route of mine) {
    describe(route.key, () => {
      const seen = new Set<string>();
      const called = new Map<string, Set<ReadName>>();
      const runs = route.urls.flatMap((url) => (route.read ? RUNS : NON_READ_RUNS).map(([s, v]) => [url, s, v] as const));
      it.each(runs)("%s · %s at %s", async (url, state, viewport) => {
        const run = await sweepPage(route, { url, state, viewport });
        for (const k of run.seen) seen.add(k);
        for (const [u, names] of run.called) for (const n of names) called.set(u, (called.get(u) ?? new Set()).add(n));
        expect(run.findings.map(formatFinding)).toEqual([]);
      });
      it("every wired and greyed row renders somewhere", () => {
        expect(staleRows(route, { seen, called }).map(formatFinding)).toEqual([]);
      });
    });
  }
  if (k === 0) {
    it("registry pages, Control table pages and swept pages are equal, nothing pending", () => {
      expect(pageSetProblems(routes)).toEqual([]);
    });
  }
}
