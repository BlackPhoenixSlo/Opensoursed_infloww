import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

vi.mock("@/lib/relay", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/lib/relay")>();
  return {
    ...mod,
    relay: {
      ...mod.relay,
      get: vi.fn(), put: vi.fn(), post: vi.fn(), patch: vi.fn(),
      delete: vi.fn(), uploadFile: vi.fn(),
    },
  };
});

vi.mock("@/contexts/UserContext", () => ({
  useUser: () => ({ user: { user_id: 1 } }),
  useOptionalUser: () => ({ user: { user_id: 1 } }),
}));
vi.mock("@/contexts/ChatterContext", () => ({
  useChatter: () => ({ chatter: null }),
  useOptionalChatter: () => ({ chatter: null }),
}));
vi.mock("@/contexts/ScopeContext", () => ({
  useScope: () => ({ scope: { kind: "all" }, accountId: null, setScope: () => {}, eventScope: "all" }),
  useScopeAccountId: () => null,
  useScopeHydrated: () => true,
  useEventScopeOverride: () => {},
}));
vi.mock("@/hooks/useRosterCounts", () => ({ useRosterCounts: () => ({}) }));
vi.mock("@/components/growth/MassMessagesSection", () => ({
  default: () => <div data-testid="mass-section">mass section</div>,
  MassAutoUnsendSection: ({ accountId, onPick }: { accountId?: string | null; onPick?: (id: string) => void }) => (
    <div data-testid="unsend-section" data-account={accountId ?? ""}>
      unsend section<button type="button" onClick={() => onPick?.("acc-2")}>unsend rail: Model B</button>
    </div>
  ),
  ScheduledSection: () => <div data-testid="scheduled-section">scheduled section</div>,
}));
vi.mock("@/components/compose/LazyMassMessageComposer", () => ({
  LazyMassMessageComposer: ({ preset, forcedAccountId }: { preset?: { onlineOnly?: boolean }; forcedAccountId?: string }) => (
    <div role="dialog" aria-label={`mass composer ${preset?.onlineOnly ? "online" : "standard"}`} data-account={forcedAccountId ?? ""} />
  ),
}));

import SmartMessagesPage from "@/components/growth/SmartMessagesPage";
import { TRIGGER_TEXT, type WiredTrigger } from "@/components/growth/AutomatedMessagesTab";
import { SM, SM_AUTOMATED_COLUMNS, SM_TRIGGERS } from "@/components/growth/smartMessagesControls";
import { EXTRA_LABEL } from "@/lib/openinflowwwwExtras";
import { relay } from "@/lib/relay";

const relayGet = relay.get as unknown as Mock;
const relayPost = relay.post as unknown as Mock;
const relayPatch = relay.patch as unknown as Mock;
const relayPut = relay.put as unknown as Mock;
const relayDelete = relay.delete as unknown as Mock;
const relayUpload = relay.uploadFile as unknown as Mock;
const allMocks = [relayGet, relayPost, relayPatch, relayPut, relayDelete, relayUpload];
const relayCalls = () => allMocks.map((m) => m.mock.calls.length);

const A = { id: "acc-1", nickname: "Model A", has_session: true };
const B = { id: "acc-2", nickname: "Model B", has_session: true };
const RULE_ID: Record<string, number> = { [A.id]: 11, [B.id]: 12 };

const capture = readFileSync(
  resolve(__dirname, "../../../docs/infloww-layouts/growth-smart-messages.md"), "utf-8",
);
const rowOf = (n: number) => {
  const row = capture.split("\n").find((l) => l.startsWith(`| growth-smart-messages#${n} |`));
  if (!row) throw new Error(`growth-smart-messages#${n} is not a row of the capture`);
  return row.split("|").map((c) => c.trim());
};
const valueOf = (n: number) => rowOf(n)[4];
const labelOf = (n: number) => valueOf(n).split(", ")[0];
const range = (from: number, to: number) => Array.from({ length: to - from + 1 }, (_, i) => from + i);
const triggerLabels = range(116, 123).map((n) => /list label "([^"]+)"/.exec(rowOf(n)[2])![1]);
const statusValues = valueOf(28).split(" / ");

const quoted = (n: number) => /"([^"]+)"/.exec(valueOf(n))![1];
const TAB_AUTOMATED = quoted(5);
const TAB_MASS = quoted(6);
const NO_DATA = valueOf(53);

let client: QueryClient;
let expectedWrites: string[] = [];

beforeEach(() => {
  allMocks.forEach((m) => m.mockReset());
  relayPut.mockImplementation((_p: string, body: { account_id: string; config: unknown }) =>
    Promise.resolve({ account_id: body.account_id, config: body.config }));
  relayPatch.mockImplementation((p: string) => Promise.resolve({ id: Number(String(p).split("/").pop()) }));
});
afterEach(() => {
  const writes = { POST: relayPost, PATCH: relayPatch, PUT: relayPut, DELETE: relayDelete, UPLOAD: relayUpload };
  const made = Object.entries(writes).flatMap(([verb, m]) =>
    m.mock.calls.map(([path]) => `${verb} ${String(path).split("?")[0]}`));
  const allowed = expectedWrites;
  expectedWrites = [];
  cleanup();
  vi.unstubAllGlobals();
  for (const w of made) expect(allowed, `unexpected relay write: ${w}`).toContain(w);
});

const WELCOME_RULE_ID: Record<string, number> = { [A.id]: 21, [B.id]: 22 };
const welcomeRule = (accountId: string, isEnabled: boolean, everySeconds = 300, message?: string | string[], followUps?: unknown[]) => ({
  id: WELCOME_RULE_ID[accountId], account_id: accountId, name: "Welcome new subscribers", kind: "send_welcome",
  is_enabled: isEnabled, every_seconds: everySeconds, trigger: { type: "interval" },
  payload: { question: "what's yours?", follow_back: true, follow_back_gate: true, ...(message ? { message } : {}), ...(followUps ? { follow_ups: followUps } : {}) },
  quiet_hours: null, created_at: "2026-02-03T12:00:00Z", last_run: null, next_due_at: null,
  has_pending_job: false,
});

const nudgeRule = (accountId: string, isEnabled: boolean) => ({
  id: RULE_ID[accountId], account_id: accountId, name: "Nudge online", kind: "nudge_online",
  is_enabled: isEnabled, every_seconds: 60, trigger: { type: "interval" }, payload: {},
  quiet_hours: null, created_at: "2026-01-05T12:00:00Z", last_run: null, next_due_at: null,
  has_pending_job: false,
});

const PURCHASE_RULE_ID: Record<string, number> = { [A.id]: 31, [B.id]: 32 };
type ExtrasFixture = { media_ids?: number[]; price_cents?: number; starts_at?: string | null; ends_at?: string | null };
type PurchaseFixture = { on: boolean; text: string } & ExtrasFixture;
const purchaseRule = (accountId: string, { on, text, ...extras }: PurchaseFixture) => ({
  id: PURCHASE_RULE_ID[accountId], account_id: accountId, name: "Message on purchase", kind: "purchase_followup",
  is_enabled: on, every_seconds: 60, trigger: { every_seconds: 60 },
  payload: { enabled: on, text, delay_range: [1, 3], ...extras },
  quiet_hours: null, created_at: "2026-01-06T12:00:00Z", last_run: null, next_due_at: null,
  has_pending_job: false,
});

const LIFECYCLE_RULE_ID: Record<string, number> = {
  expiry_message: 41, expired_message: 42, resubscribe_message: 43, birthday_message: 44,
};
type LifecycleFixture = { on: boolean; text: string; hours?: number | null; createdAt?: string; sent?: number } & ExtrasFixture;
const lifecycleRule = (accountId: string, kind: string, p: LifecycleFixture) => ({
  id: LIFECYCLE_RULE_ID[kind] + (accountId === A.id ? 0 : 100), account_id: accountId, name: kind, kind,
  is_enabled: p.on, every_seconds: 1800, trigger: { every_seconds: 1800 },
  payload: {
    enabled: p.on, text: p.text, hours: p.hours ?? null,
    ...Object.fromEntries((["media_ids", "price_cents", "starts_at", "ends_at"] as const)
      .filter((k) => p[k] !== undefined).map((k) => [k, p[k]])),
  },
  quiet_hours: null, created_at: p.createdAt ?? "2026-01-07T12:00:00Z", last_run: null, next_due_at: null,
  has_pending_job: false,
  ...(p.sent === undefined ? {} : { sent: p.sent }),
});

type Fixture = {
  lifecycle?: Record<string, Record<string, LifecycleFixture>>;
  nudge?: Record<string, boolean>;
  purchase?: Record<string, PurchaseFixture>;
  lines?: Record<string, string>;
  welcome?: Record<string, string>;
  ofOn?: Record<string, boolean>;
  welcomeRules?: Record<string, { on: boolean; everySeconds?: number; message?: string | string[]; followUps?: unknown[] }>;
  reportTz?: string;
  subscribePrice?: Record<string, number>;
  failRules?: boolean;
  noCreators?: boolean;
  fanslyB?: boolean;
  imageOnly?: boolean;
};

const EXTRAS_DEFAULTS = { media_ids: [], price_cents: 0, starts_at: null, ends_at: null, unsend_minutes: 0 };

const TEMPLATES_READ = "/api/of/v2/messages/templates";
const SETTINGS = "/api/of/v2/users/me/settings";
const TOGGLE = "/api/of/v2/users/me/reply-on-subscribe";

function stubReads({
  lifecycle = {}, nudge = {}, purchase = {}, lines = {}, welcome = {}, ofOn = {}, welcomeRules = {}, subscribePrice = {}, reportTz, failRules, noCreators, fanslyB, imageOnly,
}: Fixture) {
  const acc = (p: string) => new URLSearchParams(p.split("?")[1] ?? "").get("account_id") ?? "";
  relayGet.mockImplementation((path: string, ctx?: { accountId?: string }) => {
    const p = String(path);
    const of = ctx?.accountId ?? "";
    if (p === TEMPLATES_READ) {
      const reply = { id: `r-${of}`, template: null, text: "A saved reply, not a row", media: [] };
      const w = welcome[of];
      const slot = w && { id: `w-${of}`, template: "reply_on_subscribe", text: w, price: 0, mediaCount: 0, media: [] };
      return Promise.resolve(slot ? [reply, slot] : [reply]);
    }
    if (p === "/api/of/v2/users/me") {
      return Promise.resolve(of in subscribePrice ? { id: of, name: `${of} page`, subscribePrice: subscribePrice[of] } : { id: of });
    }
    if (p === SETTINGS) {
      return Promise.resolve({ replyOnSubscribe: !!ofOn[of] });
    }
    if (p === "/admin/settings/applied") {
      return Promise.resolve({ preferences: { tz: null, report_tz: reportTz ?? null, week_start: "monday" } });
    }
    if (p.startsWith("/admin/accounts")) {
      return Promise.resolve(noCreators ? { accounts: [], active_account_id: null } : { accounts: [A, fanslyB ? { ...B, platform: "fansly" } : B], active_account_id: A.id });
    }
    if (p.startsWith("/admin/automation-rules")) {
      if (failRules) return Promise.reject(new Error("fixture failure"));
      const id = acc(p);
      const w = welcomeRules[id];
      return Promise.resolve({ rules: [
        ...(id in nudge ? [nudgeRule(id, nudge[id])] : []),
        ...(w ? [welcomeRule(id, w.on, w.everySeconds, w.message, w.followUps)] : []),
        ...(id in purchase ? [purchaseRule(id, purchase[id])] : []),
        ...Object.entries(lifecycle[id] ?? {}).map(([kind, l]) => lifecycleRule(id, kind, l)),
      ] });
    }
    if (p.startsWith("/admin/lifecycle-message-config/buyers")) return Promise.resolve({ window_days: 7, buyers: [] });
    if (p.startsWith("/admin/lifecycle-message-config")) {
      const id = acc(p);
      const kind = new URLSearchParams(p.split("?")[1] ?? "").get("kind") ?? "";
      const hours = kind === "expiry_message" || kind === "expired_message" ? 24 : null;
      const defaults = { enabled: false, text: "", hours, messages: [], ...EXTRAS_DEFAULTS, frequency: "once" };
      const c = lifecycle[id]?.[kind];
      return Promise.resolve({
        account_id: id, kind, defaults,
        config: c ? {
          ...defaults, enabled: c.on, text: c.text, hours: c.hours ?? hours, frequency: "every",
          messages: [{ variants: [c.text], follow_ups: [], discount: null }],
        } : defaults,
      });
    }
    if (p.startsWith("/admin/purchase-followup-config")) {
      const id = acc(p);
      const defaults = { enabled: false, text: "", ...EXTRAS_DEFAULTS, frequency: "every", delay_range: [1, 3] };
      const c = purchase[id];
      return Promise.resolve({
        account_id: id, defaults,
        config: c ? (({ on, text, ...extras }) => ({ ...defaults, enabled: on, text, ...extras }))(c) : defaults,
      });
    }
    if (p.startsWith("/admin/nudge-config")) {
      const id = acc(p);
      const text = lines[id] ? [lines[id]] : [];
      return Promise.resolve({
        account_id: id, config: { enabled: true, ...(imageOnly ? { nudge_line_text: false } : {}), slots: { default: { morning_1: { text } } } }, defaults: {},
      });
    }
    return Promise.resolve({});
  });
}

async function mount(url = "/growth/smart-messages", fixture: Fixture = {}) {
  window.history.replaceState(null, "", url);
  relayGet.mockClear();
  stubReads(fixture);
  client = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: 0 }, mutations: { retry: false } },
  });
  render(<QueryClientProvider client={client}><SmartMessagesPage /></QueryClientProvider>);
  await waitFor(() => {
    const paths = relayGet.mock.calls.map(([p]) => String(p));
    expect(paths.some((p) => p.startsWith("/admin/accounts"))).toBe(true);
    if (screen.queryByRole("tabpanel", { name: TAB_AUTOMATED })) {
      expect(paths.some((p) => p.startsWith("/admin/automation-rules"))).toBe(true);
    }
    expect(client.isFetching()).toBe(0);
  });
}

const parentTabs = () => screen.getByRole("tablist", { name: "Smart Messages" });
const messageOf = (row: HTMLElement) => within(row).getAllByRole("cell")[0].querySelector("[data-sm-message]")?.textContent;
const countOf = (row: HTMLElement) => within(row).getAllByRole("cell")[0].querySelector("[data-sm-count]")?.textContent;
const tabNames = () => within(parentTabs()).getAllByRole("tab").map((t) => t.textContent);
const selected = () => within(parentTabs()).getAllByRole("tab")
  .filter((t) => t.getAttribute("aria-selected") === "true").map((t) => t.textContent);
const panel = () => screen.getByRole("tabpanel", { name: TAB_AUTOMATED });
const editorOf = (trigger: string) => {
  const d = screen.getByRole("dialog", { name: "New message" });
  expect(within(d).getByRole("combobox", { name: "Trigger" }).textContent).toBe(TRIGGER_TEXT[trigger as WiredTrigger]);
  return d;
};
const rows = () => within(panel()).getAllByRole("row").slice(1);
const before = (a: Element, b: Element) =>
  !!(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING);
const headerCreator = () => within(screen.getByRole("banner")).getByRole("combobox", { name: "Creator" });
const pickCreator = async (nickname: string) => {
  await choose(headerCreator(), new RegExp(nickname));
};

function filterBar() {
  const p = within(panel());
  return {
    search: p.getByRole("textbox", { name: labelOf(24) }),
    status: p.getByRole("combobox", { name: labelOf(27) }),
    trigger: p.getByRole("combobox", { name: labelOf(29) }),
    dateCreated: p.getByLabelText(labelOf(32)),
    reset: p.getByRole("button", { name: labelOf(36) }),
    apply: p.getByRole("button", { name: labelOf(37) }),
  };
}

async function choose(box: HTMLElement, name: string | RegExp) {
  await act(async () => { fireEvent.click(box); });
  await act(async () => { fireEvent.click(within(screen.getByRole("listbox")).getByRole("option", { name })); });
}

function optionsOf(box: HTMLElement) {
  fireEvent.click(box);
  const options = within(screen.getByRole("listbox")).getAllByRole("option");
  fireEvent.click(box);
  return options;
}

async function applyFilters(set: { search?: string; status?: string; trigger?: string }) {
  const bar = filterBar();
  await act(async () => {
    if (set.search !== undefined) fireEvent.change(bar.search, { target: { value: set.search } });
  });
  if (set.status !== undefined) await choose(bar.status, set.status || "All");
  if (set.trigger !== undefined) await choose(bar.trigger, set.trigger || "All");
  await act(async () => { fireEvent.click(bar.apply); });
}

describe("the Automated Messages catalogue matches the Layout capture on disk", () => {
  const sourcesOf = (cell: string) => cell.split(";").map((s) => s.trim());

  it.each(SM_AUTOMATED_COLUMNS.map((c) => [c.id, c] as const))("%s: its label, width and sources", (_id, c) => {
    const row = rowOf(Number(c.id.split("#")[1]));
    expect(row[4]).toBe(`${c.label}, ${c.width}px`);
    for (const s of c.sources) expect(sourcesOf(row[5])).toContain(s);
  });

  it.each(SM_TRIGGERS.map((t) => [t.id, t] as const))("%s: its list label and that label's source", (_id, t) => {
    const row = rowOf(Number(t.id.split("#")[1]));
    expect(row[2]).toContain(`list label "${t.label}"`);
    for (const s of t.sources) expect(sourcesOf(row[3])).toContain(s);
  });
});

describe("Automated Messages tab (ticket 41)", () => {
  it("renders before Mass Messages and is the default; ?tab=mass opens Mass Messages", async () => {
    for (const url of ["", "?tab=bogus", "?tab=automated"]) {
      await mount(`/growth/smart-messages${url}`);
      expect(tabNames()).toEqual([TAB_AUTOMATED, TAB_MASS, "Mass Auto Unsend Messages", "Scheduled"]);
      expect(selected()).toEqual([TAB_AUTOMATED]);
      expect(panel()).toBeTruthy();
      expect(screen.queryByTestId("mass-section")).toBeNull();
      cleanup();
    }
    for (const url of ["?tab=mass"]) {
      await mount(`/growth/smart-messages${url}`);
      expect(selected()).toEqual([TAB_MASS]);
      const mass = screen.getByRole("tabpanel", { name: TAB_MASS });
      expect(within(mass).getByTestId("mass-section")).toBeTruthy();
      expect(screen.queryByRole("tabpanel", { name: TAB_AUTOMATED })).toBeNull();
      cleanup();
    }
  });

  it("the filter bar and the column headers follow the capture's order", async () => {
    await mount();
    const bar = Object.values(filterBar());
    for (let i = 1; i < bar.length; i++) expect(before(bar[i - 1], bar[i])).toBe(true);
    const headers = within(panel()).getAllByRole("columnheader").map((h) => h.textContent);
    expect(headers).toEqual(range(39, 52).map(labelOf));
    expect(before(bar[bar.length - 1], within(panel()).getByRole("table"))).toBe(true);
  });

  it("with no nudge configured there is no row, and the capture's empty state shows", async () => {
    await mount();
    expect(within(panel()).getByText(NO_DATA)).toBeTruthy();
    expect(rows()).toHaveLength(1);
    expect(within(rows()[0]).queryByText(triggerLabels[0])).toBeNull();
  });

  it("the Nudge row exists when configured; its Status maps on to Active and off to Canceled", async () => {
    await mount(undefined, { nudge: { [A.id]: true }, lines: { [A.id]: "Hey you, fixture line" } });
    expect(rows()).toHaveLength(1);
    const cells = within(rows()[0]).getAllByRole("cell").map((c) => c.textContent);
    expect(messageOf(rows()[0])).toBe("Hey you, fixture line");
    expect(countOf(rows()[0])).toBe("1");
    expect(cells[0]).toBe(`Hey you, fixture line1${triggerLabels[0]} · ${statusValues[1]}`);
    expect(cells[1]).toBe(statusValues[1]);
    expect(cells[2]).toBe(triggerLabels[0]);
    expect(within(panel()).queryByText(NO_DATA)).toBeNull();
    cleanup();

    await mount(undefined, { nudge: { [A.id]: false } });
    const off = within(rows()[0]).getAllByRole("cell").map((c) => c.textContent);
    expect(off[1]).toBe(statusValues[3]);
    expect(off[2]).toBe(triggerLabels[0]);
  });

  it("an image-only Nudge previews the rule name, never the suppressed text line", async () => {
    await mount(undefined, { nudge: { [A.id]: true }, lines: { [A.id]: "Hey you, fixture line" }, imageOnly: true });
    expect(messageOf(rows()[0])).not.toBe("Hey you, fixture line");
    expect(within(panel()).queryByText("Hey you, fixture line")).toBeNull();
  });

  it("opening the Nudge row opens the existing nudge editor, labelled Inflowwww extra", async () => {
    await mount(undefined, { nudge: { [A.id]: true }, lines: { [A.id]: "Hey you, fixture line" } });
    expect(screen.queryByRole("dialog")).toBeNull();
    await act(async () => { fireEvent.click(within(rows()[0]).getByRole("button", { name: "Hey you, fixture line" })); });
    const dialog = editorOf(triggerLabels[0]);
    expect(within(dialog).getByRole("heading", { name: "Nudge online" })).toBeTruthy();
    const tag = within(dialog).getByText(EXTRA_LABEL);
    expect(tag.getAttribute("title")).toBe(EXTRA_LABEL);
    await waitFor(() => expect(within(dialog).getAllByRole("button", { name: "Save" }).length).toBeGreaterThan(0));
    await act(async () => { fireEvent.click(within(dialog).getByRole("button", { name: "Back" })); });
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("no mass label appears inside the tab, and the page imports none of the mass components", async () => {
    await mount(undefined, { nudge: { [A.id]: true }, lines: { [A.id]: "Hey you, fixture line" } });
    const text = panel().textContent ?? "";
    const mass = [labelOf(56), labelOf(57), labelOf(66), labelOf(73), labelOf(79), labelOf(106),
      valueOf(107).split(" / ")[0], valueOf(108).split(" / ")[0],
      "Message online fans", "Mass Nudge", "Auto-unsend"];
    for (const m of mass) expect(text, m).not.toContain(m);
    expect(text).not.toMatch(/mass/i);

    const src = readFileSync(resolve(__dirname, "SmartMessagesPage.tsx"), "utf-8");
    expect(src).not.toMatch(/MassMessagesTab|ScheduledTab|LazyMassMessageComposer|AutoUnsendPanel/);
    expect(src).toContain("<MassMessagesSection");
  });

  it("search, Status and Trigger filter the rows; Reset clears them", async () => {
    await mount(undefined, { nudge: { [A.id]: true }, lines: { [A.id]: "Hey you, fixture line" } });
    const calls = relayCalls();

    await applyFilters({ search: "nothing like it" });
    expect(within(panel()).getByText(NO_DATA)).toBeTruthy();
    await applyFilters({ search: "FIXTURE" });
    expect(rows()).toHaveLength(1);

    await applyFilters({ search: "", status: statusValues[3] });
    expect(within(panel()).getByText(NO_DATA)).toBeTruthy();
    await applyFilters({ status: statusValues[1] });
    expect(rows()).toHaveLength(1);

    await applyFilters({ status: "", trigger: triggerLabels[0] });
    expect(rows()).toHaveLength(1);

    await applyFilters({ search: "nothing like it" });
    expect(within(panel()).getByText(NO_DATA)).toBeTruthy();
    await act(async () => { fireEvent.click(filterBar().reset); });
    expect(rows()).toHaveLength(1);
    expect((filterBar().search as HTMLInputElement).value).toBe("");
    expect(relayCalls()).toEqual(calls);
  });

  it("the Status and Trigger options only include wired values, with no disabled not-wired options", async () => {
    await mount();
    const options = (el: HTMLElement) => optionsOf(el).slice(1);
    const { status, trigger } = filterBar();
    const notWired = (o: HTMLElement) => !!o.querySelector('[title="not wired"]');

    const statusOptions = options(status);
    expect(statusOptions.map((o) => o.textContent)).toEqual(statusValues);
    for (const o of statusOptions) {
      expect(o, o.textContent!).not.toHaveAttribute("aria-disabled");
      expect(notWired(o)).toBe(false);
    }

    const triggerOptions = options(trigger);
    expect(triggerOptions.map((o) => o.textContent)).toEqual(triggerLabels.slice(0, 7));
    for (const o of triggerOptions) {
      expect(o, o.textContent!).not.toHaveAttribute("aria-disabled");
      expect(notWired(o)).toBe(false);
    }
  });

  it("dead Sent to, Start date, and Created by filter placeholders are removed; empty metric cells render — cleanly", async () => {
    await mount(undefined, { nudge: { [A.id]: true } });
    const p = within(panel());
    expect(p.queryByRole("combobox", { name: labelOf(30) })).toBeNull();
    expect(p.queryByLabelText(labelOf(31))).toBeNull();
    expect(p.queryByRole("combobox", { name: labelOf(33) })).toBeNull();

    const headers = within(panel()).getAllByRole("columnheader").map((h) => h.textContent);
    const cells = within(rows()[0]).getAllByRole("cell");
    for (const name of [labelOf(42), labelOf(43)]) {
      const cell = cells[headers.indexOf(name)];
      expect(cell.textContent, name).toBe("—");
      expect(cell).not.toHaveAttribute("title", "not wired");
    }
  });

  it("Sent shows the rules list's count on a smart message's row; Nudge's stays —", async () => {
    await mount(undefined, {
      nudge: { [A.id]: true },
      lifecycle: { [A.id]: { resubscribe_message: { on: true, text: "Welcome back, fixture", sent: 1234 } } },
    });
    const headers = within(panel()).getAllByRole("columnheader").map((h) => h.textContent);
    const sentOf = (trigger: string) => within(rowOfTrigger(trigger)!).getAllByRole("cell")[headers.indexOf(labelOf(42))];
    expect(sentOf(triggerLabels[5]).textContent).toBe("1,234");
    expect(sentOf(triggerLabels[5])).not.toHaveAttribute("title", "not wired");
    expect(sentOf(triggerLabels[0]).textContent).toBe("—");
    expect(sentOf(triggerLabels[0])).not.toHaveAttribute("title", "not wired");
  });

  it("the header creator dropdown picks the Creator: the next nudge-config read and write carry the second Creator's account_id", async () => {
    await mount(undefined, {
      nudge: { [A.id]: true, [B.id]: false },
      lines: { [A.id]: "Line of Model A", [B.id]: "Line of Model B" },
    });
    expect(headerCreator().textContent).toContain(A.nickname);
    expect(messageOf(rows()[0])).toBe("Line of Model A");

    const reads = relayGet.mock.calls.length;
    await pickCreator(B.nickname);
    expect(headerCreator().textContent).toContain(B.nickname);
    await waitFor(() => expect(messageOf(rows()[0])).toBe("Line of Model B"));
    const nudgeReads = relayGet.mock.calls.slice(reads).map(([p]) => String(p))
      .filter((p) => p.startsWith("/admin/nudge-config"));
    expect(nudgeReads).toEqual([`/admin/nudge-config?account_id=${B.id}`]);
    expect(within(rows()[0]).getAllByRole("cell")[1].textContent).toBe(statusValues[3]);

    expectedWrites.push("PUT /admin/nudge-config");
    await act(async () => { fireEvent.click(within(rows()[0]).getByRole("button", { name: "Line of Model B" })); });
    const dialog = editorOf(triggerLabels[0]);
    const save = await waitFor(() => {
      const b = within(dialog).getAllByRole("button", { name: "Save" })[0];
      expect(b).not.toBeDisabled();
      return b;
    });
    await act(async () => { fireEvent.click(save); });
    await waitFor(() => expect(relayPut).toHaveBeenCalledTimes(1));
    const [path, body] = relayPut.mock.calls[0] as [string, { account_id: string }];
    expect(path).toBe("/admin/nudge-config");
    expect(body.account_id).toBe(B.id);
    expect(relayPatch).not.toHaveBeenCalled();
  });
});


const cardOf = (n: number) => {
  const m = /^card "([^"]+)", "([^"]+)"(?:, tag "([^"]+)")?;/.exec(rowOf(n)[2]);
  return m ? { title: m[1], desc: m[2], tag: m[3] ?? null } : null;
};
const triggerRows = range(116, 123);
const captureCards = triggerRows.map(cardOf).filter((c) => c !== null);
const NUDGE_CARD = cardOf(116)!;
const WELCOME_CARD = cardOf(117)!;
const PURCHASE_CARD = cardOf(118)!;
const POP_UP = labelOf(103);
const SCRATCH = valueOf(104);
const TEMPLATES = valueOf(105);
const AUTOMATED = valueOf(109);

const popUp = () => screen.getByRole("dialog", { name: POP_UP });
const automatedSection = () => within(popUp()).getByRole("region", { name: AUTOMATED });
const titleOf = (b: HTMLElement) => b.querySelector("span span")?.textContent;
const automatedCards = () => within(automatedSection()).getAllByRole("button")
  .filter((b) => b.textContent !== SCRATCH);
const cardNamed = (title: string) => automatedCards().find((b) => titleOf(b) === title)!;
const nextButton = () => within(popUp()).getByRole("button", { name: labelOf(110) });

async function openPopUp() {
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: labelOf(15) })); });
  return popUp();
}

describe("the Trigger catalogue's pop-up cards match the Layout capture on disk", () => {
  const sourcesOf = (cell: string) => cell.split(";").map((s) => s.trim());

  it.each(SM_TRIGGERS.map((t) => [t.id, t] as const))("%s: its card title, second line, tag and their sources", (_id, t) => {
    const n = Number(t.id.split("#")[1]);
    const want = cardOf(n);
    if (!want) { expect(t.card).toBeNull(); return; }
    expect(t.card).toMatchObject({ label: want.title, desc: want.desc });
    expect(t.card && "tag" in t.card ? t.card.tag : null).toBe(want.tag);
    for (const s of t.card!.sources) expect(sourcesOf(rowOf(n)[3])).toContain(s);
  });
});

describe("the Create message pop-up's Automated messages section (ticket 42)", () => {
  it("follows Mass messages, opens with Start from scratch and the template line, then the capture's cards in its Triggers order", async () => {
    await mount();
    const dialog = await openPopUp();
    const regions = within(dialog).getAllByRole("region");
    expect(regions.map((r) => r.querySelector("h3")?.textContent)).toEqual(["Quick entries", labelOf(106), AUTOMATED]);
    const section = automatedSection();
    const scratch = within(section).getByRole("button", { name: SCRATCH });
    expect(section.textContent).toContain(TEMPLATES);
    const cards = automatedCards();
    expect(before(scratch, cards[0])).toBe(true);
    expect(cards.map((c) => c.textContent)).toEqual(
      captureCards.map((c) => c.title + c.desc + (c.tag ?? "")),
    );
    expect(before(cards[cards.length - 1], within(dialog).getByRole("button", { name: labelOf(111) }))).toBe(true);
  });

  it("the section and the Trigger filter read one catalogue: same Triggers, same order, same ones wired", async () => {
    await mount();
    const { trigger } = filterBar();
    const options = optionsOf(trigger).slice(1);
    expect(options.map((o) => o.textContent)).toEqual(triggerLabels.slice(0, 7));
    await openPopUp();
    const withCard = triggerRows.filter((n) => cardOf(n) !== null);
    expect(automatedCards().map(titleOf)).toEqual(withCard.map((n) => cardOf(n)!.title));
    const wiredOptions = options.filter((o) => o.getAttribute("aria-disabled") !== "true").map((o) => o.textContent);
    const wiredCards = automatedCards().filter((c) => !(c as HTMLButtonElement).disabled).map(titleOf);
    expect(wiredOptions).toEqual(triggerLabels.slice(0, 7));
    expect(wiredCards).toEqual(withCard.map((n) => cardOf(n)!.title));
  });

  it('"Nudge", then Next, closes the pop-up and opens the existing nudge editor on the chip\'s Creator', async () => {
    await mount(undefined, { nudge: { [A.id]: true, [B.id]: true }, lines: { [B.id]: "Line of Model B" } });
    await pickCreator(B.nickname);
    await waitFor(() => expect(client.isFetching()).toBe(0));
    await openPopUp();
    expect(nextButton()).toBeDisabled();
    const nudge = cardNamed(NUDGE_CARD.title);
    expect(nudge).not.toBeDisabled();
    expect(nudge).not.toHaveAttribute("title", "not wired");
    await act(async () => { fireEvent.click(nudge); });
    expect(nudge).toHaveAttribute("aria-pressed", "true");
    const reads = relayGet.mock.calls.length;
    await act(async () => { fireEvent.click(nextButton()); });

    expect(screen.queryByRole("dialog", { name: POP_UP })).toBeNull();
    const dialog = editorOf(triggerLabels[0]);
    expect(within(dialog).getByRole("heading", { name: "Nudge online" })).toBeTruthy();
    expect(within(dialog).getByText(EXTRA_LABEL).getAttribute("title")).toBe(EXTRA_LABEL);
    await waitFor(() => expect(within(dialog).getAllByRole("button", { name: "Save" }).length).toBeGreaterThan(0));
    await waitFor(() => expect(client.isFetching()).toBe(0));
    const nudgeReads = relayGet.mock.calls.slice(reads).map(([p]) => String(p))
      .filter((p) => p.startsWith("/admin/nudge-config"));
    for (const p of nudgeReads) expect(p).toBe(`/admin/nudge-config?account_id=${B.id}`);
    expect(within(dialog).getByRole("combobox", { name: "Creator" }).textContent).toContain(B.nickname);
    await act(async () => { fireEvent.click(within(dialog).getByRole("button", { name: "Back" })); });
    expect(screen.getByRole("dialog", { name: POP_UP })).toBeTruthy();
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: labelOf(111) })); });
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it('"Priority mass message", then Next, opens its composer posting as the chip\'s Creator', async () => {
    await mount();
    await pickCreator(B.nickname);
    await openPopUp();
    const priority = within(popUp()).getByRole("button", { name: new RegExp(`^${valueOf(107).split(" / ")[0]}`) });
    await act(async () => { fireEvent.click(priority); });
    await act(async () => { fireEvent.click(nextButton()); });
    const dialog = screen.getByRole("dialog", { name: "New message" });
    await waitFor(() => expect((within(dialog).getByRole("combobox", { name: "Post as" }) as HTMLSelectElement).value).toBe(B.id));
  });

  it("the Mass Auto Unsend column shares the pick: its Creator is the composer's, both ways", async () => {
    await mount("/growth/smart-messages?tab=unsend");
    expect(screen.getByTestId("unsend-section")).toHaveAttribute("data-account", A.id);
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "unsend rail: Model B" })); });
    expect(screen.getByTestId("unsend-section")).toHaveAttribute("data-account", B.id);
    await openPopUp();
    await act(async () => { fireEvent.click(within(popUp()).getByRole("button", { name: new RegExp(`^${valueOf(108).split(" / ")[0]}`) })); });
    await act(async () => { fireEvent.click(nextButton()); });
    expect(screen.getByRole("dialog", { name: "mass composer standard" })).toHaveAttribute("data-account", B.id);
  });

  it.each([
    [108, "mass composer standard", true],
    ["Online fans", "mass composer online", false],
  ] as const)("Mass card %s opens its composer posting as the chip's Creator", async (card, title, next) => {
    await mount();
    await pickCreator(B.nickname);
    await openPopUp();
    const name = typeof card === "number" ? new RegExp(`^${valueOf(card).split(" / ")[0]}`) : new RegExp(`^${card}`);
    await act(async () => { fireEvent.click(within(popUp()).getByRole("button", { name })); });
    if (next) await act(async () => { fireEvent.click(nextButton()); });
    expect(screen.getByRole("dialog", { name: title })).toHaveAttribute("data-account", B.id);
  });

  it("greys OF mass message with the reason and drops Priority and online on a Fansly Creator's page", async () => {
    await mount("/growth/smart-messages", { fanslyB: true });
    await pickCreator(B.nickname);
    await openPopUp();
    const card = within(popUp()).getByRole("button", { name: /OF mass message/ });
    expect(card).toBeDisabled();
    expect(card).toHaveAttribute("title", "Not yet checked on Fansly");
    expect(within(popUp()).queryByRole("button", { name: /Priority mass message|Message online fans/i })).toBeNull();
    expect(within(popUp()).queryByRole("region", { name: "Quick entries" })).toBeNull();
    const calls = relayCalls();
    await act(async () => { fireEvent.click(card); });
    expect(relayCalls()).toEqual(calls);
    expect(nextButton()).toBeDisabled();
  });

  it("Start from scratch closes the pop-up and opens the automated editor on its first trigger; every card is wired", async () => {
    await mount();
    await openPopUp();
    const scratch = within(automatedSection()).getByRole("button", { name: SCRATCH });
    expect(automatedCards()).toHaveLength(captureCards.length);
    for (const c of automatedCards()) expect(c, c.textContent!).not.toBeDisabled();
    expect(scratch).not.toBeDisabled();
    expect(scratch).not.toHaveAttribute("title", "not wired");
    await act(async () => { fireEvent.click(scratch); });
    expect(screen.queryByRole("dialog", { name: POP_UP })).toBeNull();
    expect(editorOf(triggerLabels[0])).toBeTruthy();
  });

  it("a Mass card and an Automated card share the one pick: picking one unpicks the other", async () => {
    await mount();
    await openPopUp();
    const of = within(popUp()).getByRole("button", { name: new RegExp(`^${valueOf(108).split(" / ")[0]}`) });
    const nudge = cardNamed(NUDGE_CARD.title);
    await act(async () => { fireEvent.click(of); });
    expect(of).toHaveAttribute("aria-pressed", "true");
    await act(async () => { fireEvent.click(nudge); });
    expect(nudge).toHaveAttribute("aria-pressed", "true");
    expect(of).toHaveAttribute("aria-pressed", "false");
    await act(async () => { fireEvent.click(within(popUp()).getByRole("button", { name: labelOf(111) })); });
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});


const WELCOME = triggerLabels[1];
const triggerOf = (r: HTMLElement) => within(r).getAllByRole("cell")[2]?.textContent;
const welcomeRow = () => rows().find((r) => triggerOf(r) === WELCOME);
const callsTo = (m: Mock, path: string) => m.mock.calls
  .filter(([p]) => p === path)
  .map(([p, ...rest]) => [p, ...rest.slice(0, -1), (rest[rest.length - 1] as { accountId?: string } | undefined)?.accountId]);
const RULES = "/admin/automation-rules";
const rawCalls = (m: Mock, path: string) => m.mock.calls.filter(([p]) => p === path);
const ruleAt = (accountId: string) => `${RULES}/${WELCOME_RULE_ID[accountId]}`;
const welcomeEditor = () => {
  const d = editorOf(WELCOME);
  return {
    dialog: d,
    on: within(d).queryByText("Active") !== null,
    delay: within(d).getByRole("spinbutton", { name: "Check every (minutes)" }) as HTMLInputElement,
    message: within(d).getByRole("textbox", { name: "Message" }) as HTMLTextAreaElement,
    save: within(d).getByRole("button", { name: "Save" }),
  };
};

describe("the Delayed welcome row (ticket 43, bound to send_welcome by the 2026-10-18 ruling)", () => {
  it("exists only when the Creator has a send_welcome rule; its Status maps the rule on to Active and off to Canceled", async () => {
    await mount();
    expect(welcomeRow()).toBeUndefined();
    expect(within(panel()).getByText(NO_DATA)).toBeTruthy();
    cleanup();

    await mount(undefined, { welcome: { [A.id]: "Welcome in, fixture greeting" }, ofOn: { [A.id]: true } });
    expect(welcomeRow()).toBeUndefined();
    expect(callsTo(relayGet, TEMPLATES_READ)).toEqual([]);
    cleanup();

    await mount(undefined, { welcomeRules: { [A.id]: { on: true } } });
    expect(rows()).toHaveLength(1);
    const headers = within(panel()).getAllByRole("columnheader").map((h) => h.textContent);
    const cells = within(welcomeRow()!).getAllByRole("cell").map((c) => c.textContent);
    expect(messageOf(welcomeRow()!)).toBe("Welcome new subscribers");
    expect(cells[1]).toBe(statusValues[1]);
    expect(cells[2]).toBe(WELCOME);
    expect(cells[headers.indexOf(labelOf(51))]).toBe("Feb 3, 2026");
    cleanup();

    await mount(undefined, { welcomeRules: { [A.id]: { on: false } } });
    expect(within(welcomeRow()!).getAllByRole("cell")[1].textContent).toBe(statusValues[3]);
  });

  it("names the row by its message, the first of several variants", async () => {
    await mount(undefined, { welcomeRules: { [A.id]: { on: true, message: ["Hey {name}, one", "Hey {name}, two"] } } });
    expect(messageOf(welcomeRow()!)).toBe("Hey {name}, one");
  });

  it("follows the Nudge row, in the catalogue's order, and the Trigger filter and search pick it out", async () => {
    await mount(undefined, {
      nudge: { [A.id]: true }, lines: { [A.id]: "Hey you, fixture line" }, welcomeRules: { [A.id]: { on: true } },
    });
    expect(rows().map(triggerOf)).toEqual([triggerLabels[0], WELCOME]);
    await applyFilters({ trigger: WELCOME });
    expect(rows().map(triggerOf)).toEqual([WELCOME]);
    await applyFilters({ trigger: "", search: "new subscribers" });
    expect(rows().map(triggerOf)).toEqual([WELCOME]);
  });

  it("opening the row opens the Delayed welcome editor on the rule, labelled Inflowwww extra; Save writes its on/off, check interval and message", async () => {
    await mount(undefined, { welcomeRules: { [A.id]: { on: true, everySeconds: 600 } } });
    await act(async () => { fireEvent.click(within(welcomeRow()!).getByRole("button", { name: "Welcome new subscribers" })); });
    const e = welcomeEditor();
    expect(within(e.dialog).getByText(EXTRA_LABEL).getAttribute("title")).toBe(EXTRA_LABEL);
    expect(within(e.dialog).queryByRole("heading", { name: "Welcome message" })).toBeNull();
    await waitFor(() => expect(welcomeEditor().save).not.toBeDisabled());
    expect(e.on).toBe(true);
    expect(e.delay.value).toBe("10");
    expect(e.message.value).toBe("");
    expect(e.message.placeholder).toBe("Enter your message...");
    expect(within(e.dialog).queryByText(/Creator's voice/)).toBeNull();
    expect(within(e.dialog).getByLabelText("Send message to fans").closest("section")!.textContent).toMatch(/^Rules/);
    const scheduling = within(e.dialog).getByRole("button", { name: /^Frequency & scheduling/ });
    expect(scheduling.textContent).toBe("Frequency & schedulingEffective immediately, expires never");
    fireEvent.click(scheduling);
    expect(within(e.dialog).queryByRole("radiogroup", { name: "Frequency" })).toBeNull();
    expect(within(e.dialog).getByRole("radiogroup", { name: "Effective" })).toBeTruthy();

    expectedWrites.push(`PATCH ${ruleAt(A.id)}`);
    fireEvent.change(e.delay, { target: { value: "15" } });
    fireEvent.change(e.message, { target: { value: "  Hey {name}, welcome in!  " } });
    await act(async () => { fireEvent.click(e.save); });
    await waitFor(() => expect(rawCalls(relayPatch, ruleAt(A.id))).toEqual([[ruleAt(A.id), {
      is_enabled: true, every_seconds: 900,
      payload: {
        question: "what's yours?", follow_back: true, follow_back_gate: true, message: "Hey {name}, welcome in!",
        ...EXTRAS_DEFAULTS, delay_range: null,
      },
    }, { cellAccountId: "acc-1" }]]));
    expect(callsTo(relayPatch, TOGGLE)).toEqual([]);

    await act(async () => { fireEvent.click(within(e.dialog).getByRole("button", { name: "Back" })); });
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("after a save the editor says Saved and shows the rule the save answered with (the edit dropped); the next edit clears it", async () => {
    await mount(undefined, { welcomeRules: { [A.id]: { on: true, everySeconds: 600 } } });
    await act(async () => { fireEvent.click(within(welcomeRow()!).getByRole("button", { name: "Welcome new subscribers" })); });
    await waitFor(() => expect(welcomeEditor().save).not.toBeDisabled());
    relayPatch.mockImplementation(() => Promise.resolve({ ...welcomeRule(A.id, true, 17 * 60), payload: { message: "As saved" } }));
    expectedWrites.push(`PATCH ${ruleAt(A.id)}`);
    fireEvent.change(welcomeEditor().delay, { target: { value: "15" } });
    await act(async () => { fireEvent.click(welcomeEditor().save); });
    const d = welcomeEditor().dialog;
    expect(await within(d).findByText(/^Saved at: /)).toBeTruthy();
    await waitFor(() => expect(client.isFetching()).toBe(0));
    expect(welcomeEditor().delay.value).toBe("17");
    expect(welcomeEditor().message.value).toBe("As saved");
    fireEvent.change(welcomeEditor().delay, { target: { value: "18" } });
    await waitFor(() => expect(within(d).queryByText(/^Saved at: /)).toBeNull());
  });

  it("a rule appearing mid-typing (a refetch) keeps the typed draft, and Save then PATCHes that rule", async () => {
    const welcomeRules: Fixture["welcomeRules"] = {};
    await mount(undefined, { welcomeRules });
    await openPopUp();
    await act(async () => { fireEvent.click(cardNamed(WELCOME_CARD.title)); });
    await act(async () => { fireEvent.click(nextButton()); });
    await waitFor(() => expect(welcomeEditor().save).not.toBeDisabled());
    const d = welcomeEditor().dialog;
    expect(within(d).getByText(/has none yet/)).toBeTruthy();
    fireEvent.change(welcomeEditor().message, { target: { value: "Typed before the rule came" } });

    welcomeRules[A.id] = { on: false, everySeconds: 600 };
    await act(async () => { await client.invalidateQueries(); });
    await waitFor(() => expect(within(d).queryByText(/has none yet/)).toBeNull());
    expect(welcomeEditor().message.value).toBe("Typed before the rule came");

    expectedWrites.push(`PATCH ${ruleAt(A.id)}`);
    await act(async () => { fireEvent.click(welcomeEditor().save); });
    await waitFor(() => expect(rawCalls(relayPatch, ruleAt(A.id))).toHaveLength(1));
    expect(rawCalls(relayPatch, ruleAt(A.id))[0][1]).toMatchObject({ payload: { message: "Typed before the rule came" } });
    expect(rawCalls(relayPost, RULES)).toEqual([]);
  });

  async function createHeldOpen() {
    const welcomeRules: Fixture["welcomeRules"] = {};
    await mount(undefined, { welcomeRules });
    await openPopUp();
    await act(async () => { fireEvent.click(cardNamed(WELCOME_CARD.title)); });
    await act(async () => { fireEvent.click(nextButton()); });
    await waitFor(() => expect(welcomeEditor().save).not.toBeDisabled());
    let land!: () => Promise<void>;
    relayPost.mockImplementation(() => new Promise((resolve) => {
      land = async () => {
        welcomeRules[A.id] = { on: false, everySeconds: 7 * 60, message: "As created" };
        await act(async () => { resolve(welcomeRule(A.id, false, 7 * 60, "As created")); });
      };
    }));
    expectedWrites.push(`POST ${RULES}`);
    const d = welcomeEditor().dialog;
    await act(async () => { fireEvent.click(welcomeEditor().save); });
    await waitFor(() => expect(rawCalls(relayPost, RULES)).toHaveLength(1));
    return { d, land: () => land(), saving: () => within(d).getByRole("button", { name: "Saving…" }) };
  }

  it("create path: typing while the POST runs keeps Save disabled (one POST, no duplicate rule); on land the typed edit stays and the next Save PATCHes the new rule", async () => {
    const { d, land, saving } = await createHeldOpen();
    expect(saving()).toBeDisabled();
    fireEvent.change(within(d).getByRole("textbox", { name: "Message" }), { target: { value: "Typed while saving" } });
    expect(saving()).toBeDisabled();
    await act(async () => { fireEvent.click(saving()); });
    expect(rawCalls(relayPost, RULES)).toHaveLength(1);

    await land();
    await waitFor(() => expect(within(d).queryByText(/has none yet/)).toBeNull());
    await waitFor(() => expect(client.isFetching()).toBe(0));
    expect(welcomeEditor().message.value).toBe("Typed while saving");
    expect(within(d).queryByText(/^Saved at: /)).toBeNull();
    expect(rawCalls(relayPost, RULES)).toHaveLength(1);

    expectedWrites.push(`PATCH ${ruleAt(A.id)}`);
    await act(async () => { fireEvent.click(welcomeEditor().save); });
    await waitFor(() => expect(rawCalls(relayPatch, ruleAt(A.id))).toHaveLength(1));
    expect(rawCalls(relayPatch, ruleAt(A.id))[0][1]).toMatchObject({ payload: { message: "Typed while saving" } });
    expect(rawCalls(relayPost, RULES)).toHaveLength(1);
  });

  it("create path: untouched while the POST runs, on land the form reseeds from the answer and says Saved", async () => {
    const { d, land, saving } = await createHeldOpen();
    expect(saving()).toBeDisabled();
    await land();
    expect(await within(d).findByText(/^Saved at: /)).toBeTruthy();
    await waitFor(() => expect(client.isFetching()).toBe(0));
    expect(welcomeEditor().delay.value).toBe("7");
    expect(welcomeEditor().message.value).toBe("As created");
    expect(rawCalls(relayPost, RULES)).toHaveLength(1);
  });

  it("a PATCH that fails with an edit made while it ran: the error shows, the edit stays, and a retry PATCHes once", async () => {
    await mount(undefined, { welcomeRules: { [A.id]: { on: true, everySeconds: 600 } } });
    await act(async () => { fireEvent.click(within(welcomeRow()!).getByRole("button", { name: "Welcome new subscribers" })); });
    await waitFor(() => expect(welcomeEditor().save).not.toBeDisabled());
    const d = welcomeEditor().dialog;
    let fail!: () => Promise<void>;
    relayPatch.mockImplementationOnce(() => new Promise((_, reject) => {
      fail = async () => { await act(async () => { reject(new Error("relay down")); }); };
    }));
    expectedWrites.push(`PATCH ${ruleAt(A.id)}`);
    fireEvent.change(welcomeEditor().delay, { target: { value: "15" } });
    await act(async () => { fireEvent.click(welcomeEditor().save); });
    await waitFor(() => expect(rawCalls(relayPatch, ruleAt(A.id))).toHaveLength(1));
    fireEvent.change(within(d).getByRole("textbox", { name: "Message" }), { target: { value: "Typed while saving" } });
    expect(within(d).getByRole("button", { name: "Saving…" })).toBeDisabled();

    await fail();
    expect(await within(d).findByText("relay down")).toBeTruthy();
    expect(welcomeEditor().message.value).toBe("Typed while saving");
    expect(welcomeEditor().delay.value).toBe("15");
    expect(within(d).queryByText(/^Saved at: /)).toBeNull();

    await act(async () => { fireEvent.click(welcomeEditor().save); });
    await waitFor(() => expect(rawCalls(relayPatch, ruleAt(A.id))).toHaveLength(2));
    expect(rawCalls(relayPatch, ruleAt(A.id))[1][1]).toMatchObject({
      every_seconds: 900, payload: { message: "Typed while saving" },
    });
    expect(await within(d).findByText(/^Saved at: /)).toBeTruthy();
    expect(rawCalls(relayPatch, ruleAt(A.id))).toHaveLength(2);
    expect(rawCalls(relayPost, RULES)).toEqual([]);
  });

  it("untouched, the rule appears after a failed first read: the fields show it, and Save PATCHes it", async () => {
    await mount(undefined, { failRules: true });
    await openPopUp();
    await act(async () => { fireEvent.click(cardNamed(WELCOME_CARD.title)); });
    await act(async () => { fireEvent.click(nextButton()); });
    await waitFor(() => expect(welcomeEditor().save).not.toBeDisabled());
    const d = welcomeEditor().dialog;
    expect(within(d).getByText(/has none yet/)).toBeTruthy();
    expect(welcomeEditor().delay.value).toBe("5");

    stubReads({ welcomeRules: { [A.id]: { on: true, everySeconds: 1200, message: "From the server" } } });
    await act(async () => { await client.invalidateQueries(); });
    await waitFor(() => expect(within(d).queryByText(/has none yet/)).toBeNull());
    expect(welcomeEditor().on).toBe(true);
    expect(welcomeEditor().delay.value).toBe("20");
    expect(welcomeEditor().message.value).toBe("From the server");

    expectedWrites.push(`PATCH ${ruleAt(A.id)}`);
    await act(async () => { fireEvent.click(welcomeEditor().save); });
    await waitFor(() => expect(rawCalls(relayPatch, ruleAt(A.id))).toHaveLength(1));
    expect(rawCalls(relayPatch, ruleAt(A.id))[0][1]).toMatchObject({
      is_enabled: true, every_seconds: 1200, payload: { message: "From the server" },
    });
    expect(rawCalls(relayPost, RULES)).toEqual([]);
  });

  it("untouched, the rule changes in another tab: the fields follow it, and Save PATCHes it", async () => {
    const welcomeRules: Fixture["welcomeRules"] = { [A.id]: { on: true, everySeconds: 600 } };
    await mount(undefined, { welcomeRules });
    await act(async () => { fireEvent.click(within(welcomeRow()!).getByRole("button", { name: "Welcome new subscribers" })); });
    await waitFor(() => expect(welcomeEditor().save).not.toBeDisabled());
    expect(welcomeEditor().message.value).toBe("");

    welcomeRules[A.id] = { on: false, everySeconds: 1200, message: "From another tab" };
    await act(async () => { await client.invalidateQueries(); });
    await waitFor(() => expect(welcomeEditor().message.value).toBe("From another tab"));
    expect(welcomeEditor().on).toBe(false);
    expect(welcomeEditor().delay.value).toBe("20");

    expectedWrites.push(`PATCH ${ruleAt(A.id)}`);
    await act(async () => { fireEvent.click(welcomeEditor().save); });
    await waitFor(() => expect(rawCalls(relayPatch, ruleAt(A.id))).toHaveLength(1));
    expect(rawCalls(relayPatch, ruleAt(A.id))[0][1]).toMatchObject({
      is_enabled: false, every_seconds: 1200, payload: { message: "From another tab" },
    });
  });

  it("the rule changes while a PATCH runs, then the PATCH fails: the draft it sent stays, and a retry sends it", async () => {
    const welcomeRules: Fixture["welcomeRules"] = { [A.id]: { on: true, everySeconds: 600 } };
    await mount(undefined, { welcomeRules });
    await act(async () => { fireEvent.click(within(welcomeRow()!).getByRole("button", { name: "Welcome new subscribers" })); });
    await waitFor(() => expect(welcomeEditor().save).not.toBeDisabled());
    const d = welcomeEditor().dialog;
    let fail!: () => Promise<void>;
    relayPatch.mockImplementationOnce(() => new Promise((_, reject) => {
      fail = async () => { await act(async () => { reject(new Error("relay down")); }); };
    }));
    expectedWrites.push(`PATCH ${ruleAt(A.id)}`);
    fireEvent.change(welcomeEditor().delay, { target: { value: "15" } });
    await act(async () => { fireEvent.click(welcomeEditor().save); });
    await waitFor(() => expect(rawCalls(relayPatch, ruleAt(A.id))).toHaveLength(1));

    welcomeRules[A.id] = { on: false, everySeconds: 1200, message: "From another tab" };
    await act(async () => { await client.invalidateQueries(); });
    await waitFor(() => expect(screen.getAllByText("From another tab").length).toBeGreaterThan(0));
    expect(within(d).getByRole("spinbutton", { name: "Check every (minutes)" })).toHaveValue(15);
    await fail();
    expect(await within(d).findByText("relay down")).toBeTruthy();
    await waitFor(() => expect(client.isFetching()).toBe(0));
    expect(welcomeEditor().delay.value).toBe("15");
    expect(welcomeEditor().message.value).toBe("");

    await act(async () => { fireEvent.click(welcomeEditor().save); });
    await waitFor(() => expect(rawCalls(relayPatch, ruleAt(A.id))).toHaveLength(2));
    expect(rawCalls(relayPatch, ruleAt(A.id))[1][1]).toMatchObject({ is_enabled: true, every_seconds: 900 });
  });

  it("untouched, a failed first read then a failed create: when the read recovers the fields follow it, and a retry PATCHes it", async () => {
    await mount(undefined, { failRules: true });
    await openPopUp();
    await act(async () => { fireEvent.click(cardNamed(WELCOME_CARD.title)); });
    await act(async () => { fireEvent.click(nextButton()); });
    await waitFor(() => expect(welcomeEditor().save).not.toBeDisabled());
    const d = welcomeEditor().dialog;
    expect(welcomeEditor().delay.value).toBe("5");
    relayPost.mockRejectedValueOnce(new Error("relay down"));
    expectedWrites.push(`POST ${RULES}`);
    await act(async () => { fireEvent.click(welcomeEditor().save); });
    expect(await within(d).findByText("relay down")).toBeTruthy();

    stubReads({ welcomeRules: { [A.id]: { on: true, everySeconds: 1200, message: "From the server" } } });
    await act(async () => { await client.invalidateQueries(); });
    await waitFor(() => expect(within(d).queryByText(/has none yet/)).toBeNull());
    expect(welcomeEditor().on).toBe(true);
    expect(welcomeEditor().delay.value).toBe("20");
    expect(welcomeEditor().message.value).toBe("From the server");

    expectedWrites.push(`PATCH ${ruleAt(A.id)}`);
    await act(async () => { fireEvent.click(welcomeEditor().save); });
    await waitFor(() => expect(rawCalls(relayPatch, ruleAt(A.id))).toHaveLength(1));
    expect(rawCalls(relayPatch, ruleAt(A.id))[0][1]).toMatchObject({
      is_enabled: true, every_seconds: 1200, payload: { message: "From the server" },
    });
    expect(rawCalls(relayPost, RULES)).toHaveLength(1);
  });

  it("untouched, the rule deleted in another tab: the fields go back to the defaults, and Save creates it off", async () => {
    const welcomeRules: Fixture["welcomeRules"] = { [A.id]: { on: true, everySeconds: 600 } };
    await mount(undefined, { welcomeRules });
    await act(async () => { fireEvent.click(within(welcomeRow()!).getByRole("button", { name: "Welcome new subscribers" })); });
    await waitFor(() => expect(welcomeEditor().save).not.toBeDisabled());
    const d = welcomeEditor().dialog;
    expect(welcomeEditor().on).toBe(true);

    delete welcomeRules[A.id];
    await act(async () => { await client.invalidateQueries(); });
    await waitFor(() => expect(within(d).getByText(/has none yet/)).toBeTruthy());
    expect(welcomeEditor().on).toBe(false);
    expect(welcomeEditor().delay.value).toBe("5");
    expect(welcomeEditor().message.value).toBe("");

    relayPost.mockResolvedValueOnce(welcomeRule(A.id, false));
    expectedWrites.push(`POST ${RULES}`);
    await act(async () => { fireEvent.click(welcomeEditor().save); });
    await waitFor(() => expect(rawCalls(relayPost, RULES)).toHaveLength(1));
    expect(rawCalls(relayPost, RULES)[0][1]).toMatchObject({ is_enabled: false, every_seconds: 300, payload: { message: "" } });
    expect(rawCalls(relayPatch, ruleAt(A.id))).toEqual([]);
  });

  it("create lands but the refetch fails: the next Save PATCHes the created rule (no second POST)", async () => {
    await mount(undefined, { welcomeRules: {} });
    await openPopUp();
    await act(async () => { fireEvent.click(cardNamed(WELCOME_CARD.title)); });
    await act(async () => { fireEvent.click(nextButton()); });
    await waitFor(() => expect(welcomeEditor().save).not.toBeDisabled());
    const d = welcomeEditor().dialog;
    relayPost.mockResolvedValueOnce(welcomeRule(A.id, false, 7 * 60, "As created"));
    stubReads({ failRules: true });
    expectedWrites.push(`POST ${RULES}`);
    await act(async () => { fireEvent.click(welcomeEditor().save); });
    expect(await within(d).findByText(/^Saved at: /)).toBeTruthy();
    await waitFor(() => expect(client.isFetching()).toBe(0));
    expect(within(d).queryByText(/has none yet/)).toBeNull();
    expect(welcomeEditor().message.value).toBe("As created");

    fireEvent.change(welcomeEditor().message, { target: { value: "Second save" } });
    expectedWrites.push(`PATCH ${ruleAt(A.id)}`);
    await act(async () => { fireEvent.click(welcomeEditor().save); });
    await waitFor(() => expect(rawCalls(relayPatch, ruleAt(A.id))).toHaveLength(1));
    expect(rawCalls(relayPatch, ruleAt(A.id))[0][1]).toMatchObject({ every_seconds: 420, payload: { message: "Second save" } });
    expect(rawCalls(relayPost, RULES)).toHaveLength(1);
  });

  it("switches our welcome on whatever OnlyFans' own welcome reads, and never reads or writes that switch", async () => {
    await mount(undefined, { welcomeRules: { [A.id]: { on: false } }, ofOn: { [A.id]: true } });
    await act(async () => { fireEvent.click(within(welcomeRow()!).getByRole("button", { name: "Welcome new subscribers" })); });
    const e = welcomeEditor();
    expect(within(e.dialog).queryByText(/OnlyFans' own welcome/)).toBeNull();
    expect(within(e.dialog).queryByRole("button", { name: /Turn off OnlyFans/ })).toBeNull();
    const publish = within(e.dialog).getByRole("button", { name: "Publish" });
    await waitFor(() => expect(publish).not.toBeDisabled());

    expectedWrites.push(`PATCH ${ruleAt(A.id)}`);
    await act(async () => { fireEvent.click(publish); });
    await waitFor(() => expect(rawCalls(relayPatch, ruleAt(A.id))).toHaveLength(1));
    expect(rawCalls(relayPatch, ruleAt(A.id))[0][1]).toMatchObject({ is_enabled: true, every_seconds: 300 });
    expect(callsTo(relayGet, SETTINGS)).toEqual([]);
    expect(callsTo(relayPatch, TOGGLE)).toEqual([]);
  });

  it('"Subscriber welcome", then Next, opens the editor on the chip\'s Creator, where a rule is created off, with the Brain\'s defaults', async () => {
    await mount(undefined, { welcomeRules: { [A.id]: { on: true } } });
    await pickCreator(B.nickname);
    await waitFor(() => expect(client.isFetching()).toBe(0));
    expect(welcomeRow()).toBeUndefined();

    await openPopUp();
    const card = cardNamed(WELCOME_CARD.title);
    expect(card).not.toBeDisabled();
    expect(card).not.toHaveAttribute("title", "not wired");
    await act(async () => { fireEvent.click(card); });
    expect(card).toHaveAttribute("aria-pressed", "true");
    await act(async () => { fireEvent.click(nextButton()); });

    expect(screen.queryByRole("dialog", { name: POP_UP })).toBeNull();
    const e = welcomeEditor();
    expect(within(e.dialog).getByText(EXTRA_LABEL).getAttribute("title")).toBe(EXTRA_LABEL);
    await waitFor(() => expect(welcomeEditor().save).not.toBeDisabled());
    expect(e.on).toBe(false);
    expect(e.delay.value).toBe("5");

    relayPost.mockResolvedValue({ id: 99 });
    expectedWrites.push(`POST ${RULES}`);
    await act(async () => { fireEvent.click(e.save); });
    await waitFor(() => expect(rawCalls(relayPost, RULES)).toEqual([[RULES, {
      account_id: B.id, kind: "send_welcome", name: "Welcome new subscribers", every_seconds: 300, is_enabled: false,
      payload: {
        time_only: true, skip_time_bubble: false, human_pace: true, stop_on_reply: true,
        follow_back: true, follow_back_gate: true, question: "what's yours?", gif_id: "", message: "",
        ...EXTRAS_DEFAULTS, delay_range: [2, 5],
      },
    }, { cellAccountId: "acc-2" }]]));
  });
});


const PURCHASED = triggerLabels[2];
const purchasedRow = () => rows().find((r) => triggerOf(r) === PURCHASED);
const PF_CONFIG = "/admin/purchase-followup-config";
const FIXTURE_PURCHASE = { on: true, text: "Thanks for the unlock, fixture line" };

describe("the Purchased row and editor (ticket 44)", () => {
  it("exists only when the Creator has a purchase_followup rule; its Status maps the rule on to Active and off to Canceled", async () => {
    await mount();
    expect(purchasedRow()).toBeUndefined();
    cleanup();

    await mount(undefined, { purchase: { [A.id]: FIXTURE_PURCHASE } });
    expect(rows()).toHaveLength(1);
    const cells = within(purchasedRow()!).getAllByRole("cell").map((c) => c.textContent);
    expect(messageOf(purchasedRow()!)).toBe(FIXTURE_PURCHASE.text);
    expect(cells[1]).toBe(statusValues[1]);
    expect(cells[2]).toBe(PURCHASED);
    cleanup();

    await mount(undefined, { purchase: { [A.id]: { ...FIXTURE_PURCHASE, on: false } } });
    expect(within(purchasedRow()!).getAllByRole("cell")[1].textContent).toBe(statusValues[3]);
  });

  it("follows the Nudge and Delayed welcome rows, in the catalogue's order, and the Trigger filter picks it out", async () => {
    await mount(undefined, {
      nudge: { [A.id]: true }, lines: { [A.id]: "Hey you, fixture line" },
      welcomeRules: { [A.id]: { on: true } }, purchase: { [A.id]: FIXTURE_PURCHASE },
    });
    expect(rows().map(triggerOf)).toEqual([triggerLabels[0], WELCOME, PURCHASED]);
    await applyFilters({ trigger: PURCHASED });
    expect(rows().map(triggerOf)).toEqual([PURCHASED]);
  });

  it('"Purchases", then Next, opens the editor on the chip\'s Creator, off by default; Save writes its config', async () => {
    await mount();
    await pickCreator(B.nickname);
    await waitFor(() => expect(client.isFetching()).toBe(0));
    await openPopUp();
    const card = cardNamed(PURCHASE_CARD.title);
    expect(card).not.toBeDisabled();
    expect(card).not.toHaveAttribute("title", "not wired");
    await act(async () => { fireEvent.click(card); });
    await act(async () => { fireEvent.click(nextButton()); });

    expect(screen.queryByRole("dialog", { name: POP_UP })).toBeNull();
    const dialog = editorOf(PURCHASED);
    expect(within(dialog).getByText(EXTRA_LABEL).getAttribute("title")).toBe(EXTRA_LABEL);
    expect(await within(dialog).findByRole("heading", { name: "Message on purchase" })).toBeTruthy();
    expect(callsTo(relayGet, `${PF_CONFIG}?account_id=${B.id}`).length).toBeGreaterThan(0);
    expect(within(dialog).queryByText("Active")).toBeNull();
    expect((within(dialog).getByLabelText("Message") as HTMLTextAreaElement).value)
      .toBe("Thanks for your purchase, {name}! You're in for a treat!");
    expect(within(dialog).queryByText(/Purchases more than a day old/)).toBeNull();
    expect(within(dialog).getByRole("button", { name: "Publish" })).not.toBeDisabled();
    fireEvent.change(within(dialog).getByLabelText("Message"), { target: { value: "  " } });
    expect(within(dialog).getByRole("button", { name: "Publish" })).toBeDisabled();
    expect(within(dialog).getByRole("button", { name: "Save" })).not.toBeDisabled();
    expect(within(dialog).getByText("Write a message to turn this on.")).toBeTruthy();

    expectedWrites.push(`PUT ${PF_CONFIG}`);
    fireEvent.change(within(dialog).getByLabelText("Message"), { target: { value: "  Thank you, fixture fan  " } });
    expect((within(dialog).getByLabelText("Send message to fans") as HTMLSelectElement).value).toBe("on");
    expect(within(dialog).getByLabelText("Send message to fans").closest("section")!.textContent).toMatch(/^Rules.*Action/);
    const scheduling = within(dialog).getByRole("button", { name: /^Frequency & scheduling/ });
    expect(scheduling).toHaveAttribute("aria-expanded", "false");
    expect(scheduling.textContent).toBe("Frequency & schedulingEvery time it's triggered · Effective immediately, expires never");
    expect(within(dialog).queryByRole("radio", { name: "Send every time the fan matches the trigger" })).toBeNull();
    fireEvent.click(scheduling);
    expect(within(dialog).getByRole("radio", { name: "Send every time the fan matches the trigger" })).toBeChecked();
    fireEvent.change(within(dialog).getByLabelText("Delay from (minutes)"), { target: { value: "15" } });
    fireEvent.change(within(dialog).getByLabelText("Delay to (minutes)"), { target: { value: "15" } });
    await act(async () => { fireEvent.click(within(dialog).getByRole("button", { name: "Publish" })); });
    await waitFor(() => expect(relayPut.mock.calls.filter(([p]) => p === PF_CONFIG).map(([, body]) => body)).toEqual([
      { account_id: B.id, config: {
        enabled: true, text: "Thank you, fixture fan", ...EXTRAS_DEFAULTS, frequency: "every",
        delay_range: [15, 16],
      } },
    ]));
    expect(await within(dialog).findByText(/^Saved at: /)).toBeTruthy();
  });

  it("opening the row opens the same editor with the rule's saved config", async () => {
    await mount(undefined, { purchase: { [A.id]: FIXTURE_PURCHASE } });
    await act(async () => { fireEvent.click(within(purchasedRow()!).getByRole("button", { name: FIXTURE_PURCHASE.text })); });
    const dialog = editorOf(PURCHASED);
    expect(await within(dialog).findByRole("heading", { name: "Message on purchase" })).toBeTruthy();
    expect(within(dialog).getByText("Active")).toBeTruthy();
    expect((within(dialog).getByLabelText("Message") as HTMLTextAreaElement).value).toBe(FIXTURE_PURCHASE.text);
  });
});


const LM_CONFIG = "/admin/lifecycle-message-config";
const SWITCH = "/admin/automation-rules/switch";

async function openKebabCancel(trigger: string) {
  await act(async () => {
    fireEvent.click(within(actionsCell(rowOfTrigger(trigger)!)).getByRole("button", { name: `Actions for ${trigger}` }));
  });
  await act(async () => {
    fireEvent.click(within(screen.getByRole("menu", { name: `Actions for ${trigger}` })).getByRole("menuitem", { name: "Cancel" }));
  });
}

async function cancelRow(trigger: string) {
  await openKebabCancel(trigger);
  await act(async () => {
    fireEvent.click(within(screen.getByRole("dialog", { name: "Cancel message" })).getByRole("button", { name: "Proceed with cancellation" }));
  });
}
const LIFECYCLE_ROWS: [string, string][] = [
  [triggerLabels[3], "expiry_message"], [triggerLabels[4], "expired_message"],
  [triggerLabels[5], "resubscribe_message"], [triggerLabels[6], "birthday_message"],
];
const rowOfTrigger = (t: string) => rows().find((r) => triggerOf(r) === t);
const actionsCell = (r: HTMLElement) => {
  const headers = within(panel()).getAllByRole("columnheader").map((h) => h.textContent);
  return within(r).getAllByRole("cell")[headers.indexOf(labelOf(52))];
};

describe("the lifecycle Triggers, the Actions cell and Date created", () => {
  it("each lifecycle rule is a row after Purchased, in the catalogue's order, with its text and Status", async () => {
    await mount(undefined, {
      purchase: { [A.id]: FIXTURE_PURCHASE },
      lifecycle: { [A.id]: {
        birthday_message: { on: false, text: "Happy birthday, fixture" },
        expiry_message: { on: true, text: "Your sub ends soon, fixture", hours: 12 },
        expired_message: { on: true, text: "Come back, fixture", hours: 48 },
        resubscribe_message: { on: true, text: "Welcome back, fixture" },
      } },
    });
    expect(rows().map(triggerOf)).toEqual([PURCHASED, ...LIFECYCLE_ROWS.map(([t]) => t)]);
    const msgHead = screen.getByRole("columnheader", { name: "Messages" });
    expect(msgHead).toHaveClass("md:sticky", "md:left-0");
    const firstRowCells = within(rowOfTrigger(triggerLabels[6])!).getAllByRole("cell");
    expect(firstRowCells[0]).toHaveClass("md:sticky", "md:left-0", "bg-bg");
    const cells = firstRowCells.map((c) => c.textContent);
    expect(messageOf(rowOfTrigger(triggerLabels[6])!)).toBe("Happy birthday, fixture");
    expect(cells[1]).toBe(statusValues[3]);
    expect(within(rowOfTrigger(triggerLabels[3])!).getAllByRole("cell")[1].textContent).toBe(statusValues[1]);
    await applyFilters({ trigger: triggerLabels[4] });
    expect(rows().map(triggerOf)).toEqual([triggerLabels[4]]);
  });

  it("the Expired row opens its editor with the rule's text and hours; Save writes kind, text and hours", async () => {
    await mount(undefined, {
      lifecycle: { [A.id]: { expired_message: { on: true, text: "Come back, fixture", hours: 48 } } },
    });
    await act(async () => { fireEvent.click(within(rowOfTrigger(triggerLabels[4])!).getByRole("button", { name: "Come back, fixture" })); });
    const dialog = editorOf(triggerLabels[4]);
    expect(within(dialog).getByText(EXTRA_LABEL)).toBeTruthy();
    expect(await within(dialog).findByRole("heading", { name: "Expired", level: 3 })).toBeTruthy();
    expect(callsTo(relayGet, `${LM_CONFIG}?account_id=${A.id}&kind=expired_message`).length).toBeGreaterThan(0);
    expect(within(dialog).getByText("Active")).toBeTruthy();
    const hours = within(dialog).getByLabelText("Fan’s subscription expired") as HTMLInputElement;
    expect(hours.value).toBe("48");
    fireEvent.change(hours, { target: { value: "6" } });
    expect(within(dialog).getByRole("button", { name: "Save" })).toBeDisabled();
    expect(within(dialog).getByText("Hours must be a whole number from 12 to 120.")).toBeTruthy();

    expectedWrites.push(`PUT ${LM_CONFIG}`);
    fireEvent.change(hours, { target: { value: "72" } });
    fireEvent.change(within(dialog).getByLabelText("First message"), { target: { value: "  Miss you, {name}  " } });
    await act(async () => { fireEvent.click(within(dialog).getByRole("button", { name: "Save" })); });
    await waitFor(() => expect(relayPut.mock.calls.filter(([p]) => p === LM_CONFIG).map(([, body]) => body)).toEqual([
      { account_id: A.id, kind: "expired_message", config: {
        enabled: true, hours: 72, messages: [{ variants: ["Miss you, {name}"], follow_ups: [], discount: null }],
        ...EXTRAS_DEFAULTS, frequency: "every",
      } },
    ]));
    expect(await within(dialog).findByText(/^Saved at: /)).toBeTruthy();
  });

  it("a lifecycle message's variant pool: typed, added and imported variants save in order", async () => {
    await mount(undefined, {
      lifecycle: { [A.id]: { expired_message: { on: true, text: "Come back, fixture", hours: 48 } } },
    });
    await act(async () => { fireEvent.click(within(rowOfTrigger(triggerLabels[4])!).getByRole("button", { name: "Come back, fixture" })); });
    const dialog = editorOf(triggerLabels[4]);
    await within(dialog).findByRole("heading", { name: "Expired", level: 3 });
    expectedWrites.push(`PUT ${LM_CONFIG}`);
    fireEvent.click(within(dialog).getByRole("button", { name: "Add variant" }));
    fireEvent.change(within(dialog).getByLabelText("First message, variant 2"), { target: { value: "b" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Import captions" }));
    fireEvent.change(within(dialog).getByLabelText("Paste captions"), { target: { value: "c\nb" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Add pasted" }));
    await act(async () => { fireEvent.click(within(dialog).getByRole("button", { name: "Save" })); });
    await waitFor(() => expect(relayPut.mock.calls.filter(([p]) => p === LM_CONFIG).map(([, body]) => body)).toEqual([
      { account_id: A.id, kind: "expired_message", config: {
        enabled: true, hours: 48, messages: [{ variants: ["Come back, fixture", "b", "c"], follow_ups: [], discount: null }],
        ...EXTRAS_DEFAULTS, frequency: "every",
      } },
    ]));
  });

  it('"Birthday greetings", then Next, opens the Birthday editor, off by default, with no hours and Infloww\'s script as its text', async () => {
    await mount();
    await openPopUp();
    await act(async () => { fireEvent.click(cardNamed(cardOf(122)!.title)); });
    await act(async () => { fireEvent.click(nextButton()); });
    const dialog = editorOf(triggerLabels[6]);
    expect((await within(dialog).findAllByRole("heading", { name: "Birthday" })).length).toBeGreaterThan(0);
    await waitFor(() => expect(within(dialog).getByRole("button", { name: "Publish" })).not.toBeDisabled());
    expect(within(dialog).queryByText("Active")).toBeNull();
    expect(within(dialog).queryByRole("spinbutton")).toBeNull();
    const text = within(dialog).getByLabelText("First message") as HTMLTextAreaElement;
    expect(text.value).toBe("It's your special day, {name}! Have a fantastic birthday!");
    fireEvent.change(text, { target: { value: "" } });
    expect(within(dialog).getByRole("button", { name: "Publish" })).toBeDisabled();
    expect(within(dialog).getByRole("button", { name: "Save" })).not.toBeDisabled();
  });

  it("an Active row's kebab menu Cancel switches its kind off without opening the row; a Canceled row has no kebab; no disabled Duplicate placeholder exists", async () => {
    await mount(undefined, {
      nudge: { [A.id]: false },
      lifecycle: { [A.id]: { resubscribe_message: { on: true, text: "Welcome back, fixture" } } },
    });
    expect(within(actionsCell(rowOfTrigger(triggerLabels[0])!)).queryByRole("button")).toBeNull();
    expect(within(panel()).queryByRole("button", { name: "Duplicate" })).toBeNull();
    expectedWrites.push(`POST ${SWITCH}`);
    relayPost.mockResolvedValue({ action: "parked" });
    await cancelRow(triggerLabels[5]);
    await waitFor(() => expect(relayPost).toHaveBeenCalledWith(
      SWITCH, { account_id: A.id, kind: "resubscribe_message", enable: false }, { cellAccountId: "acc-1" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("after switching creators in the header dropdown, kebab Cancel targets the selected Creator", async () => {
    await mount(undefined, {
      lifecycle: {
        [A.id]: { resubscribe_message: { on: true, text: "Model A resub" } },
        [B.id]: { resubscribe_message: { on: true, text: "Model B resub" } },
      },
    });
    await pickCreator(B.nickname);
    await waitFor(() => expect(messageOf(rowOfTrigger(triggerLabels[5])!)).toBe("Model B resub"));
    expectedWrites.push(`POST ${SWITCH}`);
    relayPost.mockResolvedValue({ action: "parked" });
    await cancelRow(triggerLabels[5]);
    await waitFor(() => expect(relayPost).toHaveBeenCalledWith(
      SWITCH, { account_id: B.id, kind: "resubscribe_message", enable: false }, { cellAccountId: "acc-2" }));
  });

  it("expanding a row chevron reveals full message and variant text inline without opening the editor, and shows message count", async () => {
    await mount(undefined, {
      welcomeRules: { [A.id]: { on: true, message: ["Hey {name}, first variant", "Hey {name}, second variant"] } },
    });
    const row = welcomeRow()!;
    expect(countOf(row)).toBe("2");
    const toggle = within(row).getByRole("button", { name: `Expand ${WELCOME}` });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(within(panel()).queryByText("Hey {name}, second variant")).toBeNull();

    await act(async () => { fireEvent.click(toggle); });
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(within(row).getByRole("button", { name: `Collapse ${WELCOME}` })).toHaveAttribute("aria-expanded", "true");
    expect(within(panel()).getByText("Hey {name}, second variant")).toBeTruthy();

    await act(async () => { fireEvent.click(within(row).getByRole("button", { name: `Collapse ${WELCOME}` })); });
    expect(within(panel()).queryByText("Hey {name}, second variant")).toBeNull();
  });

  it("the count badge matches the numbered lines the row expands to, follow-ups included", async () => {
    await mount(undefined, {
      welcomeRules: { [A.id]: { on: true, message: ["first", "second"], followUps: [{ text: "later", delay_minutes: 5 }] } },
    });
    const row = welcomeRow()!;
    await act(async () => { fireEvent.click(within(row).getByRole("button", { name: `Expand ${WELCOME}` })); });
    const items = within(panel().querySelector(`[data-sm-expanded="${WELCOME}"]`) as HTMLElement).getAllByRole("listitem");
    expect(items.map((li) => li.textContent)).toEqual(["1.first", "2.second", "3.later"]);
    expect(countOf(row)).toBe(String(items.length));
  });

  it("a generated welcome expands to its configured question and counts one collection", async () => {
    await mount(undefined, { welcomeRules: { [A.id]: { on: true } } });
    const row = welcomeRow()!;
    expect(countOf(row)).toBe("1");
    await act(async () => { fireEvent.click(within(row).getByRole("button", { name: `Expand ${WELCOME}` })); });
    expect(within(panel()).getAllByText("what's yours?").length).toBeGreaterThan(0);
  });

  it("Cancel asks first in Infloww's dialog; Not now closes it and writes nothing", async () => {
    await mount(undefined, { lifecycle: { [A.id]: { resubscribe_message: { on: true, text: "Welcome back, fixture" } } } });
    const calls = relayCalls();
    await openKebabCancel(triggerLabels[5]);
    const dialog = screen.getByRole("dialog", { name: "Cancel message" });
    expect(within(dialog).getByText("The selected smart message will no longer be sent.")).toBeTruthy();
    expect(within(dialog).getByText("Welcome back, fixture")).toBeTruthy();
    expect(within(dialog).getAllByRole("button").filter((b) => b.getAttribute("aria-label") !== "Close").map((b) => b.textContent))
      .toEqual(["Not now", "Proceed with cancellation"]);
    await act(async () => { fireEvent.click(within(dialog).getByRole("button", { name: "Not now" })); });
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(relayPost).not.toHaveBeenCalled();
    expect(relayCalls()).toEqual(calls);
  });

  it("after a row's Cancel, its editor reopens on the rule as it is now, not a stale On", async () => {
    const lifecycle = { [A.id]: { resubscribe_message: { on: true, text: "Welcome back, fixture" } } };
    await mount(undefined, { lifecycle });
    client.setQueryDefaults(["lifecycle-message-config"], { gcTime: 5 * 60_000 });
    const open = async () => {
      await act(async () => { fireEvent.click(within(rowOfTrigger(triggerLabels[5])!).getByRole("button", { name: "Welcome back, fixture" })); });
      const dialog = editorOf(triggerLabels[5]);
      await within(dialog).findByRole("heading", { name: "Resubscribe" });
      return dialog;
    };
    let dialog = await open();
    expect(within(dialog).getByText("Active")).toBeTruthy();
    await act(async () => { fireEvent.click(within(dialog).getByRole("button", { name: "Back" })); });

    expectedWrites.push(`POST ${SWITCH}`);
    relayPost.mockImplementation(() => { lifecycle[A.id].resubscribe_message.on = false; return Promise.resolve({ action: "parked" }); });
    await cancelRow(triggerLabels[5]);
    await waitFor(() => expect(client.isFetching()).toBe(0));
    dialog = await open();
    await waitFor(() => expect(within(editorOf(triggerLabels[5])).queryByText("Active")).toBeNull());
    expect(within(dialog).getByRole("button", { name: "Publish" })).toBeTruthy();
  });

  it("on a free page, Expiring soon, Expired and Resubscribe are refused with Infloww's message, in the pop-up and the editor", async () => {
    const refusal = `${A.id} page is a free subscription profile and is unable to create this message`;
    await mount(undefined, {
      subscribePrice: { [A.id]: 0 },
      lifecycle: { [A.id]: { expired_message: { on: false, text: "Come back, fixture", hours: 48 } } },
    });
    await openPopUp();
    await waitFor(() => expect(cardNamed(cardOf(119)!.title)).toBeDisabled());
    for (const n of [119, 120, 121]) {
      const card = cardNamed(cardOf(n)!.title);
      expect(card).toBeDisabled();
      expect(card).toHaveAttribute("title", refusal);
      expect(within(card).getByText(refusal)).toBeTruthy();
    }
    expect(cardNamed(cardOf(122)!.title)).not.toBeDisabled();
    await act(async () => { fireEvent.click(within(popUp()).getByRole("button", { name: labelOf(111) })); });

    await act(async () => { fireEvent.click(within(rowOfTrigger(triggerLabels[4])!).getByRole("button", { name: "Come back, fixture" })); });
    const dialog = editorOf(triggerLabels[4]);
    await within(dialog).findByRole("heading", { name: "Expired", level: 3 });
    expect(within(dialog).getByRole("button", { name: "Publish" })).toBeDisabled();
    expect(within(dialog).getByRole("button", { name: "Publish" })).toHaveAttribute("title", refusal);
    expect(within(dialog).getByText(refusal)).toBeTruthy();
  });

  it("on a paid page the three cards stay wired", async () => {
    await mount(undefined, { subscribePrice: { [A.id]: 9.99 } });
    await openPopUp();
    for (const n of [119, 120, 121]) expect(cardNamed(cardOf(n)!.title)).not.toBeDisabled();
  });

  it("Date created keeps the rows created inside the picked days, applied by Search; Reset clears it", async () => {
    await mount(undefined, {
      nudge: { [A.id]: true },
      lifecycle: { [A.id]: {
        birthday_message: { on: true, text: "Happy birthday, fixture", createdAt: "2026-03-10T12:00:00Z" },
      } },
      reportTz: "UTC",
    });
    expect(rows()).toHaveLength(2);
    const field = filterBar().dateCreated.closest("[role=group]") as HTMLElement;
    const [from, to] = Array.from(field.querySelectorAll("input"));
    await act(async () => { fireEvent.change(from, { target: { value: "2026-03-01" } }); });
    expect(rows()).toHaveLength(2);
    await act(async () => { fireEvent.click(filterBar().apply); });
    expect(rows().map(triggerOf)).toEqual([triggerLabels[6]]);
    await act(async () => { fireEvent.change(to, { target: { value: "2026-03-09" } }); });
    await act(async () => { fireEvent.click(filterBar().apply); });
    expect(within(panel()).getByText(NO_DATA)).toBeTruthy();
    await act(async () => { fireEvent.click(filterBar().reset); });
    expect(rows()).toHaveLength(2);
  });
});


describe("the header row and the Automated filter bar and table read like the bundle (ticket 54)", () => {
  it("the header row holds the title, header creator dropdown, then Learn and New Message, all above the tab strip; no left creator rail renders", async () => {
    await mount();
    const title = screen.getByRole("heading", { level: 1 });
    const creator = headerCreator();
    const learn = screen.getByRole("button", { name: labelOf(11) });
    const create = screen.getByRole("button", { name: labelOf(15) });
    const header = screen.getByRole("banner");
    expect(header.contains(title)).toBe(true);
    expect(title.textContent).toBe(SM.title.label);
    for (const el of [creator, learn, create]) expect(header.contains(el)).toBe(true);
    expect(before(title, creator) && before(creator, learn) && before(learn, create)).toBe(true);
    expect(screen.queryByTestId("of-creator-column")).toBeNull();
    expect(before(create, parentTabs())).toBe(true);
    expect(header.contains(parentTabs())).toBe(false);
  });

  it("Learn carries the book icon and opens its tip; New Message carries the plus; the picked tab is M1", async () => {
    await mount();
    const learn = screen.getByRole("button", { name: labelOf(11) });
    expect(learn.querySelector("svg.lucide-book-open")).toBeTruthy();
    expect(learn).toBeEnabled();
    expect(learn).not.toHaveAttribute("title", "not wired");
    expect(learn).toHaveClass("text-accent");
    const create = screen.getByRole("button", { name: labelOf(15) });
    expect(create.querySelector("svg.lucide-plus")).toBeTruthy();
    const [automated, mass] = within(parentTabs()).getAllByRole("tab");
    expect(automated).toHaveAttribute("aria-selected", "true");
    expect(automated).toHaveClass("text-accent");
    expect(automated).toHaveAttribute("aria-controls", "sm-panel-automated");
    expect(mass).toHaveAttribute("aria-selected", "false");
    expect(mass).not.toHaveClass("text-accent");
    await act(async () => { fireEvent.click(mass); });
    expect(mass).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("tabpanel", { name: TAB_MASS }).id).toBe(mass.getAttribute("aria-controls"));
  });

  it("Date created is a working day-picker range; disabled Start date placeholder is removed", async () => {
    await mount();
    const calls = relayCalls();
    expect(within(panel()).queryByLabelText(labelOf(31))).toBeNull();
    const field = filterBar().dateCreated.closest("[role=group]") as HTMLElement | null;
    expect(field, labelOf(32)).toBeTruthy();
    const ends = Array.from(field!.querySelectorAll("input"));
    expect(ends.map((e) => e.getAttribute("placeholder"))).toEqual(["Start date", "End date"]);
    for (const e of ends) {
      expect(e).not.toBeDisabled();
      await act(async () => { fireEvent.focus(e); });
      expect(e.type).toBe("date");
      await act(async () => { fireEvent.blur(e); });
      await act(async () => { fireEvent.click(e); });
    }
    expect(relayCalls()).toEqual(calls);
  });

  it('every filter select shows the bundle\'s placeholder "All" (#27, #29)', async () => {
    await mount();
    const { status, trigger } = filterBar();
    for (const s of [status, trigger]) {
      expect(s.textContent).toBe("All");
      expect(optionsOf(s)[0].textContent).toBe("All");
    }
  });

  it("Date created renders in the Agency's report time zone (#51)", async () => {
    for (const [reportTz, want] of [["Pacific/Kiritimati", "Jan 6, 2026"], ["Pacific/Pago_Pago", "Jan 5, 2026"]]) {
      await mount(undefined, { nudge: { [A.id]: true }, reportTz });
      const headers = within(panel()).getAllByRole("columnheader").map((h) => h.textContent);
      await waitFor(() => {
        const cell = within(rows()[0]).getAllByRole("cell")[headers.indexOf(labelOf(51))];
        expect(cell.textContent, reportTz).toBe(want);
      });
      cleanup();
    }
  });

  it("loading draws placeholder rows (no text); the read-failure line carries the Inflowwww extra label; No Data does not", async () => {
    window.history.replaceState(null, "", "/growth/smart-messages");
    stubReads({});
    const answer = relayGet.getMockImplementation()!;
    relayGet.mockImplementation((path: string, ctx?: unknown) =>
      String(path).startsWith("/admin/automation-rules") ? new Promise(() => {}) : answer(path, ctx));
    client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
    render(<QueryClientProvider client={client}><SmartMessagesPage /></QueryClientProvider>);
    await waitFor(() => expect(panel().querySelectorAll("tbody [data-loading]").length).toBeGreaterThan(0));
    expect(within(panel()).queryByText(/Loading/)).toBeNull();
    expect(within(panel()).queryByText(NO_DATA)).toBeNull();
    cleanup();

    await mount(undefined, { failRules: true });
    expect(within(panel()).getByText("Couldn't load this Creator's automations.")).toHaveAttribute("title", EXTRA_LABEL);
    cleanup();

    await mount();
    expect(within(panel()).getByText(NO_DATA)).not.toHaveAttribute("title");
  });

  it("with no Creator no creator column and no creator select shows", async () => {
    window.history.replaceState(null, "", "/growth/smart-messages");
    stubReads({ noCreators: true });
    client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
    render(<QueryClientProvider client={client}><SmartMessagesPage /></QueryClientProvider>);
    await waitFor(() => {
      expect(relayGet.mock.calls.some(([p]) => String(p).startsWith("/admin/accounts"))).toBe(true);
      expect(client.isFetching()).toBe(0);
    });
    expect(screen.queryByTestId("of-creator-column")).toBeNull();
    expect(screen.queryByRole("combobox", { name: "Creator" })).toBeNull();
  });
});


const cellOf = (r: HTMLElement, label: string) => {
  const headers = within(panel()).getAllByRole("columnheader").map((h) => h.textContent);
  return within(r).getAllByRole("cell")[headers.indexOf(label)];
};

describe("the Smart Message settings on the Trigger editors and the list", () => {
  it("the Purchased editor saves media at a price, Frequency, an Effective date in the report time zone and Auto-unsend", async () => {
    await mount(undefined, { purchase: { [A.id]: { ...FIXTURE_PURCHASE, media_ids: [7, 8] } }, reportTz: "Europe/Berlin" });
    await act(async () => { fireEvent.click(within(purchasedRow()!).getByRole("button", { name: FIXTURE_PURCHASE.text })); });
    const dialog = editorOf(PURCHASED);
    expect(await within(dialog).findByRole("heading", { name: "Message on purchase" })).toBeTruthy();
    const save = within(dialog).getByRole("button", { name: "Save" });
    const price = within(dialog).getByLabelText("Message price");
    fireEvent.change(price, { target: { value: "2" } });
    expect(save).toBeDisabled();
    expect(within(dialog).getAllByText("Minimum $3 USD")).toHaveLength(2);
    fireEvent.change(price, { target: { value: "200.01" } });
    expect(save).toBeDisabled();
    expect(within(dialog).getByText("Maximum $200 USD")).toBeTruthy();
    fireEvent.change(price, { target: { value: "12.5" } });
    expect(save).not.toBeDisabled();

    fireEvent.click(within(dialog).getByRole("button", { name: /^Frequency & scheduling/ }));
    fireEvent.click(within(dialog).getByRole("radio", { name: "Send only once when the fan matches the trigger" }));
    const effective = within(dialog).getByRole("radiogroup", { name: "Effective" });
    fireEvent.click(within(effective).getByRole("radio", { name: "Scheduled date" }));
    expect(save).toBeDisabled();
    fireEvent.change(within(dialog).getByLabelText("Effective date"), { target: { value: "2026-11-01T09:30" } });
    expect(within(dialog).getByText("Times in Europe/Berlin.")).toBeTruthy();
    await act(async () => { fireEvent.click(within(dialog).getByRole("button", { name: "Auto-unsend" })); });
    const unsend = screen.getByRole("dialog", { name: "Auto unsend settings" });
    fireEvent.click(within(unsend).getByRole("checkbox", { name: "Unsend messages" }));
    fireEvent.change(within(unsend).getByLabelText("Unsend after (hours)"), { target: { value: "24" } });
    expect(within(unsend).getByText("Unsend after 1 minute to 23 hours")).toBeTruthy();
    expect(within(unsend).getByRole("button", { name: "Save" })).toBeDisabled();
    fireEvent.change(within(unsend).getByLabelText("Unsend after (hours)"), { target: { value: "1" } });
    fireEvent.change(within(unsend).getByLabelText("Unsend after (minutes)"), { target: { value: "30" } });
    expect(within(unsend).getByText("A paid message is never unsent: only a free one is.")).toBeTruthy();
    await act(async () => { fireEvent.click(within(unsend).getByRole("button", { name: "Save" })); });

    expectedWrites.push(`PUT ${PF_CONFIG}`);
    await act(async () => { fireEvent.click(save); });
    await waitFor(() => expect(relayPut.mock.calls.filter(([p]) => p === PF_CONFIG).map(([, body]) => body)).toEqual([
      { account_id: A.id, config: {
        enabled: true, text: FIXTURE_PURCHASE.text, media_ids: [7, 8], price_cents: 1250, frequency: "once",
        starts_at: "2026-11-01T08:30:00.000Z", ends_at: null, unsend_minutes: 90,
      } },
    ]));
  });

  it("a lifecycle editor refuses a price with no media and an Expiry before its Effective date", async () => {
    await mount(undefined, { lifecycle: { [A.id]: { birthday_message: { on: true, text: "Happy birthday, fixture" } } } });
    await act(async () => { fireEvent.click(within(rowOfTrigger(triggerLabels[6])!).getByRole("button", { name: "Happy birthday, fixture" })); });
    const dialog = editorOf(triggerLabels[6]);
    expect((await within(dialog).findAllByRole("heading", { name: "Birthday" })).length).toBeGreaterThan(0);
    await waitFor(() => expect(within(dialog).getByText("Active")).toBeTruthy());
    const save = within(dialog).getByRole("button", { name: "Save" });
    expect(within(dialog).queryByLabelText("Send message to fans")).toBeNull();
    fireEvent.change(within(dialog).getByLabelText("Message price"), { target: { value: "5" } });
    expect(within(dialog).getByText("Add media to set a price")).toBeTruthy();
    expect(save).toBeDisabled();
    fireEvent.change(within(dialog).getByLabelText("Message price"), { target: { value: "" } });

    const scheduling = within(dialog).getByRole("button", { name: /^Frequency & scheduling/ });
    expect(scheduling.textContent).toBe("Frequency & schedulingEvery time it's triggered · Effective immediately, expires never");
    fireEvent.click(scheduling);
    const frequency = within(dialog).getByRole("radiogroup", { name: "Frequency" });
    expect(within(frequency).getByRole("radio", { name: "Send every time the fan matches the trigger" })).toBeChecked();
    expect(within(frequency).getByText(/we recommend having multiple collections/)).toBeTruthy();
    fireEvent.click(within(frequency).getByRole("radio", { name: "Send only once when the fan matches the trigger" }));
    expect(within(frequency).queryByText(/we recommend having multiple collections/)).toBeNull();
    fireEvent.click(within(within(dialog).getByRole("radiogroup", { name: "Effective" })).getByRole("radio", { name: "Scheduled date" }));
    fireEvent.change(within(dialog).getByLabelText("Effective date"), { target: { value: "2026-11-02T10:00" } });
    fireEvent.click(within(within(dialog).getByRole("radiogroup", { name: "Expiry" })).getByRole("radio", { name: "Scheduled date" }));
    fireEvent.change(within(dialog).getByLabelText("Expiry date"), { target: { value: "2026-11-01T10:00" } });
    expect(within(dialog).getByText("The Expiry must come after the Effective date")).toBeTruthy();
    expect(save).toBeDisabled();
    fireEvent.click(within(within(dialog).getByRole("radiogroup", { name: "Expiry" })).getByRole("radio", { name: "Never" }));
    expect(save).not.toBeDisabled();
  });

  it("the list fills Attachment(s), Price, Start date and End date from a rule's settings, and its Status from its dates", async () => {
    await mount(undefined, {
      purchase: { [A.id]: { ...FIXTURE_PURCHASE, media_ids: [1, 2], price_cents: 1500, starts_at: "2099-01-01T12:00:00+00:00" } },
      lifecycle: { [A.id]: {
        birthday_message: { on: true, text: "Happy birthday, fixture", ends_at: "2020-01-02T12:00:00+00:00" },
        resubscribe_message: { on: true, text: "Welcome back, fixture" },
      } },
    });
    const purchased = purchasedRow()!;
    expect(cellOf(purchased, "Attachment(s)").textContent).toBe("2 media");
    expect(cellOf(purchased, "Price").textContent).toBe("$15");
    expect(cellOf(purchased, "Start date").textContent).toBe("Jan 1, 2099");
    expect(cellOf(purchased, "End date").textContent).toBe("--");
    expect(cellOf(purchased, "Status").textContent).toBe("Scheduled");
    const birthday = rowOfTrigger(triggerLabels[6])!;
    expect(cellOf(birthday, "Status").textContent).toBe("Completed");
    expect(cellOf(birthday, "End date").textContent).toBe("Jan 2, 2020");
    const resub = rowOfTrigger(triggerLabels[5])!;
    expect(cellOf(resub, "Status").textContent).toBe("Active");
    expect(["Attachment(s)", "Price", "Start date"].map((c) => cellOf(resub, c).textContent)).toEqual(["--", "--", "--"]);
    await applyFilters({ status: "Scheduled" });
    expect(rows().map(triggerOf)).toEqual([PURCHASED]);
  });
});

describe("a Trigger editor's dialog: Escape closes only a clean draft", () => {
  const escape = () => act(async () => { fireEvent.keyDown(document.activeElement ?? document.body, { key: "Escape" }); });
  const openPurchased = async () => {
    await mount(undefined, { purchase: { [A.id]: FIXTURE_PURCHASE } });
    await act(async () => { fireEvent.click(within(purchasedRow()!).getByRole("button", { name: FIXTURE_PURCHASE.text })); });
    const dialog = editorOf(PURCHASED);
    await within(dialog).findByRole("heading", { name: "Message on purchase" });
    return dialog;
  };
  it("Purchased, untouched: Escape closes", async () => {
    await openPurchased();
    await escape();
    expect(screen.queryByRole("dialog")).toBeNull();
  });
  it("Purchased, typed: Escape does nothing; Back asks, then closes", async () => {
    const dialog = await openPurchased();
    fireEvent.change(within(dialog).getByLabelText("Message"), { target: { value: "typed" } });
    await escape();
    expect(editorOf(PURCHASED)).toBeTruthy();
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
    await act(async () => { fireEvent.click(within(dialog).getByRole("button", { name: "Back" })); });
    expect(confirm).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("dialog")).toBeNull();
    confirm.mockRestore();
  });
  it("Expired, hours typed: Escape does nothing", async () => {
    await mount(undefined, { lifecycle: { [A.id]: { expired_message: { on: true, text: "Come back, fixture", hours: 48 } } } });
    await act(async () => { fireEvent.click(within(rowOfTrigger(triggerLabels[4])!).getByRole("button", { name: "Come back, fixture" })); });
    const dialog = editorOf(triggerLabels[4]);
    await within(dialog).findByRole("heading", { name: "Expired", level: 3 });
    fireEvent.change(within(dialog).getByLabelText("Fan’s subscription expired"), { target: { value: "72" } });
    await escape();
    expect(editorOf(triggerLabels[4])).toBeTruthy();
  });
  it("Delayed welcome: untouched Escape closes; an edit holds it", async () => {
    await mount(undefined, { welcomeRules: { [A.id]: { on: true, everySeconds: 600 } } });
    const open = async () => {
      await act(async () => { fireEvent.click(within(welcomeRow()!).getByRole("button", { name: "Welcome new subscribers" })); });
      await waitFor(() => expect(welcomeEditor().save).not.toBeDisabled());
    };
    await open();
    await escape();
    expect(screen.queryByRole("dialog")).toBeNull();
    await open();
    await act(async () => { fireEvent.change(welcomeEditor().delay, { target: { value: "15" } }); });
    await escape();
    expect(screen.getByRole("dialog")).toBeTruthy();
  });
  it("editor header renders visible Back chevron and formatted Saved at timestamp in report time zone", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(Date.UTC(2026, 5, 25, 14, 21));
    try {
      await mount(undefined, { purchase: { [A.id]: FIXTURE_PURCHASE }, reportTz: "Europe/Berlin" });
      await act(async () => { fireEvent.click(within(purchasedRow()!).getByRole("button", { name: FIXTURE_PURCHASE.text })); });
      const dialog = editorOf(PURCHASED);
      await within(dialog).findByRole("heading", { name: "Message on purchase" });
      const back = within(dialog).getByRole("button", { name: "Back" });
      expect(back).toHaveTextContent("Back");
      expect(back.querySelector("svg")).toBeTruthy();
      expectedWrites.push(`PUT ${PF_CONFIG}`);
      await act(async () => { fireEvent.click(within(dialog).getByRole("button", { name: "Save" })); });
      const stamp = await within(dialog).findByText(/^Saved at: /);
      expect(stamp.textContent?.replace(/\s+/g, " ")).toBe("Saved at: Jun 25, 4:21 PM");
    } finally {
      vi.useRealTimers();
    }
  });
});
