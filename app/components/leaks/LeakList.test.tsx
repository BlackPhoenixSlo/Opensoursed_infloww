import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";

vi.mock("@/lib/relay", async (importOriginal) => {
  const real = await importOriginal<typeof import("@/lib/relay")>();
  return { ...real, relay: { get: vi.fn(), put: vi.fn(), post: vi.fn(), delete: vi.fn() } };
});

import { AllModels } from "./LeakTracker";
import type { Leak, LeakCounts, LeakPill } from "./leakView";
import { relay, RelayError } from "@/lib/relay";
import { renderWithProviders } from "@/test-utils";

const relayGet = relay.get as unknown as Mock;
const TODAY = new Date().toISOString();
const OLD = "2026-11-01T09:00:00Z";

const leak = (i: number, pill: LeakPill, over: Partial<Leak> = {}): Leak => ({
  leak_id: `lk_${String(i).padStart(4, "0")}`, url: `https://site${i}.example-leaks.test/v/${i}`, leak_site: "example-leaks.test",
  kind: "page", sources: ["google_web"], title: `Mia Vale set ${i}`, pill, came_back: false, found_on_first_scan: true,
  first_seen_at: OLD, last_up_at: null, last_probe_at: OLD, origin_status: null, account_id: "acc-a", preview: null, ...over,
});

const PAGE1 = [
  ...Array.from({ length: 9 }, (_, i) => leak(i + 1, "live")),
  leak(10, "live", { came_back: true }),
  leak(11, "cached", { found_on_first_scan: false, first_seen_at: TODAY }),
  leak(12, "listed", { kind: "mega", url: "https://mega.example-index.test/folder/x" }),
];
const PAGE2 = [leak(13, "live"), leak(14, "gone"), leak(15, "live", { kind: "telegram", url: "https://t.me/example" })];
const COUNTS: LeakCounts = { live: 11, cached: 1, gone: 1, listed: 1, not_checked: 0, found_on_first_scan: 14, came_back_30d: 1 };

const serve = (routes: Record<string, unknown | (() => unknown)>) => relayGet.mockImplementation(async (path: string) => {
  if (!(path in routes)) throw new RelayError(404, "Not Found");
  const v = routes[path];
  return typeof v === "function" ? (v as () => unknown)() : v;
});
const pages = { "/admin/leaks/all": { leaks: PAGE1, next_cursor: "c2", stale: false }, "/admin/leaks/all?cursor=c2": { leaks: PAGE2, next_cursor: null, stale: false } };
const onPick = vi.fn();
const show = (counts: LeakCounts | null = null) =>
  renderWithProviders(<AllModels accountId={null} names={{ "acc-a": "Mia Vale" }} onPick={onPick} onPreview={vi.fn()} previews={false}
    counts={counts} week={{ new: 0, gone: 0 }} summary={null} />);
const table = () => screen.findByRole("table", { name: "All Leaks" });
const ids = (t: HTMLElement) => within(t).getAllByRole("row").flatMap((r) => (r.dataset.leak ? [r.dataset.leak] : []));
const chip = (name: RegExp) => within(screen.getByRole("group", { name: "Filter Leaks" })).getByRole("button", { name });

beforeEach(() => {
  relayGet.mockReset();
  onPick.mockReset();
});
afterEach(() => cleanup());

describe("AllLeaks table", () => {
  it("renders the columns, the Creator, site parts, kind and the New and Came back badges", async () => {
    serve(pages);
    show(COUNTS);
    const t = await table();
    expect(within(t).getAllByRole("columnheader").map((h) => h.textContent)).toEqual(
      ["Creator", "Status", "Site", "Kind", "First seen", "Last checked"]);
    const row = (id: string) => t.querySelector(`[data-leak="${id}"]`) as HTMLElement;
    const link = within(row("lk_0001")).getByRole("link");
    expect(link.textContent).toBe("site1.example-leaks.test/v/1");
    expect(link.getAttribute("title")).toBe("Mia Vale set 1");
    expect(link.getAttribute("target")).toBe("_blank");
    expect(link.getAttribute("rel")).toBe("noreferrer noopener");
    expect(row("lk_0010").textContent).toContain("Came back");
    expect(row("lk_0001").textContent).not.toMatch(/New/);
    fireEvent.click(within(row("lk_0001")).getByRole("button", { name: "Mia Vale" }));
    expect(onPick).toHaveBeenCalledWith("acc-a");
    fireEvent.click(chip(/^Cached/));
    expect(row("lk_0011").textContent).toMatch(/CachedNew/);
  });

  it("chip counts come from counts, not from loaded rows, and empty chips hide", async () => {
    serve(pages);
    show(COUNTS);
    await table();
    const labels = within(screen.getByRole("group", { name: "Filter Leaks" })).getAllByRole("button").map((b) => b.textContent);
    expect(labels).toEqual(["All14", "Live11", "Cached1", "Came back1", "New today1", "Listed1", "Gone1"]);
    expect(screen.getByText("14 found")).toBeTruthy();
    expect(chip(/^All/).getAttribute("aria-pressed")).toBe("true");
  });

  it("shows the first 10, then Show all loads the remaining pages by cursor", async () => {
    serve(pages);
    show(COUNTS);
    const t = await table();
    expect(ids(t)).toHaveLength(10);
    expect(screen.getByText("Showing 10 of 14")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Show all" }));
    await waitFor(() => expect(ids(screen.getByRole("table", { name: "All Leaks" }))).toHaveLength(15));
    expect(relayGet).toHaveBeenCalledWith("/admin/leaks/all?cursor=c2", { accountId: null });
    expect(screen.queryByRole("button", { name: "Show all" })).toBeNull();
    expect(screen.queryByText(/^Showing/)).toBeNull();
  });

  it("stops Show all at a repeated cursor", async () => {
    let fetched = 0;
    serve({ ...pages, "/admin/leaks/all?cursor=c2": () => ({
      leaks: [], next_cursor: ++fetched === 1 ? "c2" : null, stale: false,
    }) });
    show();
    await table();
    fireEvent.click(screen.getByRole("button", { name: "Show all" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Couldn't load more Leaks.");
    expect(fetched).toBe(1);
  });

  it("leaves further pages to Load more after ten automatic requests", async () => {
    serve(Object.fromEntries(Array.from({ length: 12 }, (_, index) => [
      index === 0 ? "/admin/leaks/all" : `/admin/leaks/all?cursor=c${index}`,
      { leaks: index === 0 ? PAGE1.slice(0, 1) : [], next_cursor: index === 11 ? null : `c${index + 1}`, stale: false },
    ])));
    show();
    await table();
    fireEvent.click(chip(/^Gone/));
    fireEvent.click(screen.getByRole("button", { name: "Show all" }));
    const more = await screen.findByRole("button", { name: "Load more" }, { timeout: 15000 });
    expect(relayGet).toHaveBeenCalledTimes(11);
    fireEvent.click(more);
    await waitFor(() => expect(screen.queryByRole("button", { name: "Load more" })).toBeNull());
    expect(relayGet).toHaveBeenCalledTimes(12);
  }, 20000);

  it("a chip filters the loaded rows and Show all fetches the rest of that filter", async () => {
    serve(pages);
    show(COUNTS);
    await table();
    fireEvent.click(chip(/^Gone/));
    expect(chip(/^Gone/).getAttribute("aria-pressed")).toBe("true");
    expect(screen.getByText("No matching Leaks loaded yet.")).toBeTruthy();
    expect(screen.getByText("Showing 0 of 1")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Show all" }));
    await waitFor(() => expect(ids(screen.getByRole("table", { name: "All Leaks" }))).toEqual(["lk_0014"]));
    fireEvent.click(chip(/^Came back/));
    expect(ids(screen.getByRole("table", { name: "All Leaks" }))).toEqual(["lk_0010"]);
    fireEvent.click(chip(/^New today/));
    expect(ids(screen.getByRole("table", { name: "All Leaks" }))).toEqual(["lk_0011"]);
  });

  it("with no counts the chips have no numbers and the total is open-ended", async () => {
    serve(pages);
    show();
    await table();
    const labels = within(screen.getByRole("group", { name: "Filter Leaks" })).getAllByRole("button").map((b) => b.textContent);
    expect(labels).toEqual(["All", "Live", "Cached", "Came back", "New today", "Listed", "Gone"]);
    expect(screen.getByText("12+ found")).toBeTruthy();
    expect(screen.getByText("Showing 10")).toBeTruthy();
  });

  it("Not checked yet shows only when the count is above zero", async () => {
    serve(pages);
    show({ ...COUNTS, not_checked: 2 });
    await table();
    expect(chip(/^Not checked yet/).textContent).toBe("Not checked yet2");
  });

  it("maps kinds to the five labels", async () => {
    serve({ "/admin/leaks/all": { leaks: [
      leak(1, "live", { kind: "page", preview: { vertical: "videos", seen_at: OLD } }),
      leak(2, "listed", { kind: "mega" }),
      leak(3, "listed", { kind: "telegram" }),
      leak(4, "live", { kind: "media" }),
      leak(5, "live", { kind: "file_host" }),
    ], next_cursor: null, stale: false } });
    show();
    const t = await table();
    expect([...t.querySelectorAll("[data-leak-kind]")].map((k) => k.textContent)).toEqual(["Video", "Folder", "Channel", "Image set", "Page"]);
  });

  it("the Came back and New badges sit beside the pill", async () => {
    serve(pages);
    show(COUNTS);
    const t = await table();
    const status = (id: string) => [...(t.querySelector(`[data-leak="${id}"] [data-pill]`) as HTMLElement).parentElement!.children] as HTMLElement[];
    const check = (id: string, want: string[]) => {
      const kids = status(id);
      expect(kids.map((k) => k.dataset.pill ?? k.dataset.badge)).toEqual(want);
    };
    check("lk_0010", ["live", "came_back"]);
    fireEvent.click(chip(/^Cached/));
    check("lk_0011", ["cached", "new"]);
  });
});

describe("one tally for the strip and the chips", () => {
  const cell = (key: string) => document.querySelector(`[data-cell="${key}"] dd`)!.textContent;
  const labels = () => within(screen.getByRole("group", { name: "Filter Leaks" })).getAllByRole("button").map((b) => b.textContent);

  it("while pages remain, the strip and chips show the service counts with New today from the rows", async () => {
    serve(pages);
    show({ ...COUNTS, came_back_30d: 3 });
    await table();
    expect([cell("new"), cell("back"), cell("up")]).toEqual(["1", "3", "12"]);
    expect(labels()).toEqual(["All14", "Live11", "Cached1", "Came back3", "New today1", "Listed1", "Gone1"]);
  });

  it("once every page is in, the strip and every chip count the rows", async () => {
    serve({ "/admin/leaks/all": { leaks: PAGE1, next_cursor: null, stale: false } });
    show({ ...COUNTS, came_back_30d: 3, gone: 4 });
    await table();
    expect([cell("new"), cell("back"), cell("up")]).toEqual(["1", "1", "11"]);
    expect(document.querySelector('[data-cell="gone"]')!.textContent).toContain("0 gone in total");
    expect(labels()).toEqual(["All12", "Live10", "Cached1", "Came back1", "New today1", "Listed1"]);
  });

  describe("Los Angeles viewer at 10:00 local", () => {
    beforeEach(() => {
      vi.useFakeTimers({ toFake: ["Date"], now: new Date("2026-11-27T18:00:00Z") });
      const real = Intl.DateTimeFormat.prototype.resolvedOptions;
      vi.spyOn(Intl.DateTimeFormat.prototype, "resolvedOptions").mockImplementation(function (this: Intl.DateTimeFormat) {
        return { ...real.call(this), timeZone: "America/Los_Angeles" };
      });
    });
    afterEach(() => {
      vi.useRealTimers();
      vi.restoreAllMocks();
    });

    it.each([["pages remain", "c2"], ["every page in", null]] as const)("%s: a Leak new on the UTC day reads Yesterday in the strip, chips and rows", async (_, cursor) => {
      const utcToday = leak(20, "live", { found_on_first_scan: false, first_seen_at: "2026-11-27T04:00:00Z" });
      serve({
        "/admin/leaks/all": { leaks: [utcToday, ...PAGE1.slice(0, 3)], next_cursor: cursor, stale: false },
        "/admin/leaks/all?cursor=c2": { leaks: [], next_cursor: null, stale: false },
      });
      show({ ...COUNTS, live: 4, cached: 0, gone: 0, listed: 0, came_back_30d: 0 });
      const t = await table();
      expect(cell("new")).toBe("0");
      expect(labels()).not.toContainEqual(expect.stringMatching(/^New today/));
      const row = t.querySelector('[data-leak="lk_0020"]') as HTMLElement;
      expect(row.textContent).toContain("Yesterday");
      expect(row.querySelector('[data-badge="new"]')).toBeNull();
    });
  });
});

describe("Show all threshold", () => {
  const realMatch = window.matchMedia;
  afterEach(() => { window.matchMedia = realMatch; });
  const width = (phone: boolean) => {
    window.matchMedia = ((q: string) => ({
      matches: phone && q === "(max-width: 767.98px)", media: q, addEventListener() {}, removeEventListener() {},
    })) as unknown as typeof window.matchMedia;
  };

  it.each([
    ["desktop", false, 10, 10],
    ["phone", true, 6, 6],
  ] as const)("at %s width shows the first %i before Show all", async (_w, phone, rows, shown) => {
    width(phone);
    serve(pages);
    show(COUNTS);
    const t = await table();
    expect(ids(t)).toHaveLength(rows);
    expect(screen.getByText(`Showing ${shown} of 14`)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Show all" }));
    await waitFor(() => expect(ids(screen.getByRole("table", { name: "All Leaks" }))).toHaveLength(15));
  });

  it("at phone width six Leaks fit with no Show all", async () => {
    width(true);
    serve({ "/admin/leaks/all": { leaks: PAGE1.slice(0, 6), next_cursor: null, stale: false } });
    show();
    expect(ids(await table())).toHaveLength(6);
    expect(screen.queryByRole("button", { name: "Show all" })).toBeNull();
  });
});
