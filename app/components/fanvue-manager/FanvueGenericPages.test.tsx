import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, screen, within } from "@testing-library/react";

import { controlReason, controlText, fanvueControl, type ControlId } from "@/lib/fanvueControls";
import { FanvueReadsProvider, type FanvueReads } from "@/lib/fanvueReads";
import { fixtureFanvueReads } from "@/lib/fanvueFixtures";
import { INVENTORY, fanvueLookup, fanvueRouteOf, hubChildren, landsOn, rendersPage } from "@/lib/fanvueManagerRoute";
import { renderWithProviders } from "@/test-utils";

vi.mock("@/lib/plugins.generated.register", () => ({ PLUGINS: [] }));
vi.mock("next/navigation", () => ({
  usePathname: () => window.location.pathname,
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  useSearchParams: () => new URLSearchParams(window.location.search),
}));

import { HubBackLink } from "./FanvueGenericPages";
import { FanvueManagerPage, PAGE_BODIES } from "./FanvueManagerPage";

const reason = (pattern: string) => controlReason(fanvueControl(`nav#${pattern}` as ControlId));
const text = (pattern: string) => controlText(fanvueControl(`nav#${pattern}` as ControlId));
const readCalls: string[] = [];
const noReads = Object.fromEntries(Object.keys(fixtureFanvueReads()).map((n) => [n, () => {
  readCalls.push(n);
  throw new Error(`read ${n}`);
}])) as unknown as FanvueReads;

function open(pattern: string, title: string) {
  window.history.replaceState(null, "", "/fanvue-manager/x?creator=fv-a");
  renderWithProviders(
    <FanvueReadsProvider factory={() => noReads}><FanvueManagerPage pageKey={pattern as never} title={title} /></FanvueReadsProvider>,
  );
}

const fetchSpy = vi.fn(() => Promise.reject(new Error("no fetch")));
beforeEach(() => {
  readCalls.length = 0;
  fetchSpy.mockClear();
  vi.stubGlobal("fetch", fetchSpy);
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const LACKS_LEAD = "Fanvue's API doesn't offer this page.";
const NOT_WIRED_LEAD = "This page isn't wired yet.";
const GREYED = INVENTORY.filter((r) => r.kind === "greyed");
const HUBS = INVENTORY.filter((r) => r.kind === "hub");

describe("greyed pages", () => {
  it.each(GREYED.map((r) => [r.pattern, r] as const))("%s shows its title and the Lacks or Not wired reason, no reads", (_, row) => {
    open(row.pattern, row.title);
    expect(screen.getByRole("heading", { name: row.title })).toBeInTheDocument();
    const page = screen.getByTestId("fanvue-greyed");
    expect(page).toHaveAttribute("data-oi-reason", reason(row.pattern));
    expect(page.textContent).not.toMatch(/platform_lacks:|not wired:|Relay/);
    const st = fanvueControl(`nav#${row.pattern}` as ControlId);
    const why = st.status === "greyed" ? st.why : undefined;
    expect(screen.queryByTestId("fanvue-greyed-why")?.textContent ?? null).toBe(why ?? null);
    expect(screen.queryByText(text(row.pattern)!)).toBeNull();
    const lead = st.status === "greyed" && st.kind === "lacks" ? LACKS_LEAD : NOT_WIRED_LEAD;
    expect(screen.getByText(lead)).toBeInTheDocument();
    expect(screen.queryByText(lead === LACKS_LEAD ? NOT_WIRED_LEAD : LACKS_LEAD)).toBeNull();
    expect(readCalls).toEqual([]);
    expect(fetchSpy).not.toHaveBeenCalled();
    if (row.hub) expect(screen.getByRole("link", { name: /^←/ })).toHaveAttribute("href", `/fanvue-manager${row.hub}?creator=fv-a`);
  });

  it.each([
    ["/drops", "Drops", LACKS_LEAD],
    ["/settings/payouts/vat", "Tax", LACKS_LEAD],
    ["/messages/new", "New mass message", NOT_WIRED_LEAD],
    ["/settings/creator/automated-messages", "Automated messages", NOT_WIRED_LEAD],
  ])("%s leads with its status heading", (pattern, title, lead) => {
    open(pattern, title);
    expect(screen.getByText(lead)).toBeInTheDocument();
  });

  it("/settings/connect-management redirects to Agency connections, which links back to Settings keeping ?creator=", () => {
    const hop = fanvueRouteOf("settings", ["connect-management"], "fv-a");
    expect(hop).toEqual({ kind: "redirect", to: "/fanvue-manager/connect-manager?creator=fv-a" });
    const url = new URL(hop!.kind === "redirect" ? hop!.to : "", window.location.origin);
    const [section, ...path] = url.pathname.split("/").slice(2);
    const hit = fanvueLookup(section, path)!;
    window.history.replaceState(null, "", url.pathname + url.search);
    renderWithProviders(
      <FanvueReadsProvider factory={() => noReads}><FanvueManagerPage pageKey={hit.row.pattern} title={hit.row.title} /></FanvueReadsProvider>,
    );
    expect(screen.getByRole("heading", { name: "Agency connections" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "← Settings" })).toHaveAttribute("href", "/fanvue-manager/settings?creator=fv-a");
  });

  it("/settings/creator/tracking-links redirects to Tracking links, whose back link is Creator settings keeping ?creator=", () => {
    const hop = fanvueRouteOf("settings", ["creator", "tracking-links"], "fv-a");
    expect(hop).toEqual({ kind: "redirect", to: "/fanvue-manager/tracking-links?creator=fv-a" });
    const url = new URL(hop!.kind === "redirect" ? hop!.to : "", window.location.origin);
    const hit = fanvueLookup("tracking-links", [])!;
    expect(hit.row.hub).toBe("/settings/creator");
    window.history.replaceState(null, "", url.pathname + url.search);
    renderWithProviders(<HubBackLink hub={hit.row.hub!} />);
    expect(screen.getByRole("link", { name: "← Creator settings" })).toHaveAttribute("href", "/fanvue-manager/settings/creator?creator=fv-a");
  });

  it("the automated-messages page names the double-send risk; My AI says its chatbot may reply alongside ours", () => {
    open("/settings/creator/automated-messages", "Automated messages");
    expect(screen.getByTestId("fanvue-greyed-why")).toHaveTextContent(/may send alongside our welcome automation/);
    cleanup();
    open("/my-ai", "My AI");
    expect(screen.getByTestId("fanvue-greyed-why")).toHaveTextContent(/may still reply to fans alongside our AI/);
  });
});

describe("hub pages", () => {
  it.each(HUBS.map((r) => [r.pattern, r] as const))("%s lists its children with their statuses, no reads", (_, row) => {
    open(row.pattern, row.title);
    expect(screen.getByRole("heading", { name: row.title })).toBeInTheDocument();
    const list = screen.getByTestId("fanvue-hub");
    const kids = hubChildren(row.pattern);
    expect(within(list).getAllByRole("listitem")).toHaveLength(kids.length);
    for (const kid of kids) {
      const why = reason(kid.pattern);
      if (why) {
        const btn = within(list).getByText(kid.title).closest("button");
        expect(btn).toHaveAttribute("aria-disabled", "true");
        expect(btn).toHaveAttribute("title", text(kid.pattern));
        expect(btn).toHaveAttribute("data-oi-reason", why);
        expect(btn).toHaveTextContent(text(kid.pattern)!);
        expect(btn?.textContent).not.toMatch(/platform_lacks:|not wired:|Relay/);
      } else if (landsOn(kid.pattern)) {
        expect(within(list).getByRole("link", { name: new RegExp(`^${kid.title}\\s*Open$`) })).toHaveAttribute("href", `/fanvue-manager${kid.pattern}?creator=fv-a`);
      } else {
        expect(within(list).getByText(kid.title).parentElement).toHaveTextContent("Coming soon");
      }
    }
    expect(readCalls).toEqual([]);
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("/settings links Account and greys Password with its reason", () => {
    open("/settings", "Settings");
    expect(screen.getByRole("link", { name: /^Account\s*Open$/ })).toHaveAttribute("href", "/fanvue-manager/settings/account?creator=fv-a");
    const password = screen.getByRole("button", { name: /^Password/ });
    expect(password).toHaveTextContent("PasswordFanvue's official API doesn't offer this");
    expect(password).toHaveAttribute("data-oi-reason", "platform_lacks:account_security");
    expect(password).toHaveClass("max-sm:flex-col", "max-sm:items-start");
    const reasonSpan = within(password).getByText("Fanvue's official API doesn't offer this");
    expect(reasonSpan).toHaveClass("sm:truncate");
    expect(reasonSpan).not.toHaveClass("truncate");
    expect(screen.queryByText("Cookies")).toBeNull();
  });

  it("/settings/creator lists the automated-message editor greyed with the double-send reason and no link", () => {
    open("/settings/creator", "Creator settings");
    const editor = screen.getByText("Automated message").closest("button");
    expect(editor).toHaveAttribute("aria-disabled", "true");
    expect(editor).toHaveTextContent(/may send alongside our welcome automation/);
    expect(editor?.closest("a")).toBeNull();
    expect(document.querySelector('a[href*="{"]')).toBeNull();
  });
});

it("every page the router renders, other than hub and greyed, has a body", () => {
  const bodies = INVENTORY.filter((r) => rendersPage(r) && r.kind !== "hub" && r.kind !== "greyed" && !r.pattern.includes("?"));
  for (const r of bodies) expect(PAGE_BODIES[r.pattern], r.pattern).toBeDefined();
});

it("a page has a body exactly when it is a read or tracer page", () => {
  for (const r of INVENTORY.filter((r) => !r.pattern.includes("?"))) expect(r.pattern in PAGE_BODIES, r.pattern).toBe(r.kind === "read" || r.kind === "tracer");
});
