import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";

vi.mock("@/lib/relay", async (importOriginal) => {
  const real = await importOriginal<typeof import("@/lib/relay")>();
  return { ...real, relay: { get: vi.fn(), put: vi.fn(), post: vi.fn(), delete: vi.fn() } };
});

import { leakKeys } from "./leakKeys";
import { useLeakPages } from "./leakRead";
import type { LeakRemovalPage } from "./leakView";
import type { OfferRead } from "./offerVideo";
import { RemovalArea, RemovalCta } from "@/components/leaks/RemovalArea";
import { canOffer, INACTIVE_BODY, leadLine, showRemovalArea, type Removal, type RemovalOffer } from "@/components/leaks/removalOffer";
import { relay } from "@/lib/relay";
import { makeTestQueryClient, renderWithProviders } from "@/test-utils";

const relayPost = relay.post as unknown as Mock;
const relayGet = relay.get as unknown as Mock;
const SCENES = { google: [], google_images: [], mega: [], forum: [], x: [] };
const CONTACT = "https://removal.example/contact?text=Hi%2C%20I%27d%20like%20help";
const UPDATED = "2026-11-27T04:05:00Z";
const removal = (over: Partial<Removal> = {}): Removal =>
  ({ status: "none", view: "offer", notices_updated_at: UPDATED, stale: false, counts: null, offer_snoozed_until: null, ...over });
const offer = (over: Partial<RemovalOffer> = {}): RemovalOffer =>
  ({ contact_url: CONTACT, angle: "came_back", n: 2, ...over });
const CTA = "Contact us to start removal";
const card = () => screen.queryByRole("region", { name: "Removal" });
const cta = () => screen.queryByRole("button", { name: CTA });
const READ = { offer: offer(), preview_leak: null, video: null, scenes: SCENES, last_checked_at: UPDATED,
  counts: { live: 14, cached: 5, gone: 3, listed: 4, not_checked: 0 } };
function Area({ removal: r, offer: o }: { removal: Removal | null; offer: RemovalOffer | null }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      {showRemovalArea(r, o) && <RemovalArea name="Mia Vale" removal={r} />}
      <RemovalCta previews={false} creatorId="acc-a" scopeAccountId="acc-b" name="Mia Vale" removal={r} offer={o} open={open} onOpen={setOpen} />
    </>
  );
}
const show = (r: Removal | null, o: RemovalOffer | null = null) => renderWithProviders(<Area removal={r} offer={o} />);

beforeEach(() => {
  for (const m of Object.values(relay) as Mock[]) m.mockReset();
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe("Removal area views", () => {
  it("hidden shows nothing at all", () => {
    const { container } = show(removal({ status: "unknown", view: "hidden", stale: true }), null);
    expect(container.textContent).toBe("");
  });

  it("no removal read shows nothing", () => {
    const { container } = show(null);
    expect(container.textContent).toBe("");
  });

  it("an available offer shows the CTA and help line without a removal card", () => {
    show(removal(), offer());
    expect(screen.getByText("Opens a message to the Removal team")).toBeTruthy();
    expect(cta()).toBeTruthy();
    expect(card()).toBeNull();
  });

  it("none with no offer (Team Leader) shows the card without a CTA", () => {
    show(removal(), null);
    expect(within(card()!).getByRole("heading", { name: "Removal is not active for Mia" })).toBeTruthy();
    expect(within(card()!).getByText(INACTIVE_BODY)).toBeTruthy();
    expect(cta()).toBeNull();
  });

  it("pending reads Removal starting with the notices line and never a CTA", () => {
    show(removal({ status: "pending", view: "starting" }), null);
    expect(within(card()!).getByRole("heading", { name: "Removal starting" })).toBeTruthy();
    expect(screen.getByText(/^Notices updated /)).toBeTruthy();
    expect(cta()).toBeNull();
  });

  it("active reads managed by the Removal team with tiles from the counts", () => {
    show(removal({ status: "active", view: "track", counts: { noticed: 18, gone_after_notice: 14, gone_no_notice: 0, delisted: 0, live_after_notice: 4 } }));
    const c = card()!;
    expect(within(c).getByRole("heading", { name: "Removal active — managed by the Removal team" })).toBeTruthy();
    expect(within(c).getByText("They check each Leak, file the notices and follow up. Counts update after each daily check.")).toBeTruthy();
    const tiles = c.querySelector('dl[aria-label="Removal counts"]')!;
    expect([...tiles.children].map((t) => t.textContent)).toEqual(["Notices sent18", "Gone after notice14", "Still up after notice4"]);
    expect(cta()).toBeNull();
  });

  it("active with no counts (stale) shows no tiles and says the feed is not updated", () => {
    show(removal({ status: "active", view: "track", counts: null, notices_updated_at: null, stale: true }));
    expect(card()!.querySelector('dl[aria-label="Removal counts"]')).toBeNull();
    expect(screen.getByText("Notices not updated yet")).toBeTruthy();
  });

  it("former shows the inactive card, its tiles and the CTA when offered", () => {
    show(removal({ status: "former", view: "past", counts: { noticed: 2, gone_after_notice: 2, live_after_notice: 0 } }), offer());
    const c = card()!;
    expect(within(c).getByRole("heading", { name: "Removal is not active for Mia" })).toBeTruthy();
    expect(c.querySelector('dl[aria-label="Removal counts"]')!.children).toHaveLength(3);
    expect(cta()).toBeTruthy();
  });
});

describe("showRemovalArea", () => {
  it.each([
    ["missing removal", null, offer(), false],
    ["hidden", removal({ view: "hidden" }), offer(), false],
    ["available offer", removal(), offer(), false],
    ["absent offer", removal(), null, true],
    ["snoozed offer", removal({ offer_snoozed_until: UPDATED }), offer(), true],
    ["starting", removal({ view: "starting" }), null, true],
    ["track", removal({ view: "track" }), null, true],
    ["past", removal({ view: "past" }), offer(), true],
  ] as const)("%s", (_, r, o, want) => {
    expect(showRemovalArea(r, o)).toBe(want);
  });
});

describe("canOffer", () => {
  it.each<[string, Removal | null, RemovalOffer | null, boolean]>([
    ["offer view with an offer", removal(), offer(), true],
    ["past view with an offer", removal({ status: "former", view: "past" }), offer(), true],
    ["no offer (Team Leader)", removal(), null, false],
    ["no removal read", null, offer(), false],
    ["hidden", removal({ view: "hidden" }), offer(), false],
    ["snoozed", removal({ offer_snoozed_until: "2026-12-04T12:00:00Z" }), offer(), false],
  ])("%s -> %s", (_, r, o, want) => {
    expect(canOffer(r, o)).toBe(want);
  });
});

describe("Removal offer card", () => {
  it.each([
    ["came_back", 3, "3 leaks came back in the last 30 days."],
    ["cached", 2, "2 leaks are gone from the site but still show in Google."],
    ["live_30d", 4, "4 leaks have been up for 30 days or more."],
    ["new_week", 1, "1 new leak this week."],
    ["new_week", 2, "2 new leaks this week."],
    ["came_back", 1, "1 leak came back in the last 30 days."],
    ["cached", 1, "1 leak is gone from the site but still shows in Google."],
    ["live_30d", 1, "1 leak has been up for 30 days or more."],
    ["visible", 1, "1 leak is up right now."],
    ["visible", 5, "5 leaks are up right now."],
    ["clean", 0, "No live leaks found. The Removal team also handles removals if you need them."],
  ] as const)("the %s angle reads its copy-table line", (angle, n, line) => {
    expect(leadLine(offer({ angle, n }))).toBe(line);
  });

  it("the CTA carries its icon and its help line", () => {
    show(removal(), offer());
    const button = screen.getByRole("button", { name: CTA });
    expect(button.querySelector("svg")).toBeTruthy();
    expect(button.parentElement!.textContent).toContain("Opens a message to the Removal team");
  });

  it("the only CTA opens the popup, whose contact link is contact_url exactly in a new tab with no referrer", async () => {
    relayGet.mockResolvedValue(READ);
    const { container } = show(removal(), offer());
    expect(screen.queryByRole("link")).toBeNull();
    expect(screen.getAllByRole("button").map((b) => b.textContent)).toEqual([CTA]);
    expect(container.querySelector("form, input, select, [role=switch]")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: CTA }));
    const dialog = await screen.findByRole("dialog", { name: "Start removal for Mia Vale" });
    expect(relayGet).toHaveBeenCalledWith("/admin/leaks/watches/acc-a/offer", { accountId: "acc-b" });
    expect(await within(dialog).findByText("26 Leaks found")).toBeTruthy();
    const link = await within(dialog).findByRole("link", { name: "Message the Removal team" });
    expect(link.getAttribute("href")).toBe(CONTACT);
    expect(link.getAttribute("target")).toBe("_blank");
    expect(link.getAttribute("rel")).toBe("noopener noreferrer");
    expect(link.getAttribute("referrerpolicy")).toBe("no-referrer");
    expect(within(dialog).getAllByRole("link")).toHaveLength(1);
    expect(relayPost).not.toHaveBeenCalled();
  });

  it("reads a persisted snooze on mount and shows the offer when the read changes", () => {
    vi.useFakeTimers({ toFake: ["Date"], now: new Date("2026-11-27T12:00:00Z") });
    const { rerender } = show(removal({ offer_snoozed_until: "2026-12-04T12:00:00Z" }));
    expect(screen.getByText("Removal offer hidden until 4 Dec.")).toBeTruthy();
    expect(cta()).toBeNull();
    rerender(<Area removal={removal()} offer={offer()} />);
    expect(cta()).toBeTruthy();
    expect(screen.queryByText(/^Removal offer hidden/)).toBeNull();
  });

  it("Not now in the popup keeps the offer hidden when the Creator refetch fails", async () => {
    vi.useFakeTimers({ toFake: ["Date"], now: new Date("2026-11-27T12:00:00Z") });
    relayPost.mockResolvedValue({ offer_snoozed_until: "2026-12-04T12:00:00Z" });
    let watchReads = 0;
    relayGet.mockImplementation(async (path: string) => {
      if (path.endsWith("/offer")) return READ;
      watchReads += 1;
      if (watchReads > 1) throw new Error("refetch failed");
      return { leaks: [], next_cursor: null, stale: false, removal: removal(), offer: offer() };
    });
    function Drill() {
      const { data } = useLeakPages<LeakRemovalPage>(
        leakKeys.watch("acc-a", "acc-b"), "/admin/leaks/watches/acc-a", "acc-b",
      );
      const page = data?.pages[0];
      return page && <Area removal={page.removal} offer={page.offer} />;
    }
    const client = makeTestQueryClient();
    client.setDefaultOptions({ queries: { gcTime: Infinity, retry: false } });
    const offerKey = leakKeys.offer("acc-a", "acc-b");
    client.setQueryData<OfferRead>(offerKey, {
      offer: offer(), preview_leak: null, video: null, scenes: SCENES, last_checked_at: UPDATED, counts: null, report: null,
    });
    const otherScope = [leakKeys.setup("acc-c"), leakKeys.roster("acc-c"), leakKeys.all("acc-c"), leakKeys.watch("acc-a", "acc-c")];
    for (const key of otherScope) client.setQueryData(key, {});
    renderWithProviders(<Drill />, client);
    fireEvent.click(await screen.findByRole("button", { name: CTA }));
    fireEvent.click(await within(await screen.findByRole("dialog")).findByRole("button", { name: "Not now" }));
    await waitFor(() => expect(client.getQueryState(leakKeys.watch("acc-a", "acc-b"))?.status).toBe("error"));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(cta()).toBeNull();
    expect(watchReads).toBe(2);
    expect(client.getQueryState(offerKey)).toBeUndefined();
    expect(otherScope.map((key) => client.getQueryState(key)?.isInvalidated)).toEqual([true, true, true, true]);
    expect(relayPost).toHaveBeenCalledWith("/admin/leaks/watches/acc-a/offer-snooze", { snoozed: true }, { accountId: "acc-b" });
    expect(screen.getByText("Removal offer hidden until 4 Dec.")).toBeTruthy();
    expect(screen.queryByRole("button")).toBeNull();
    expect(screen.queryByText(/undo/i)).toBeNull();
  });

  it("a failed Not now keeps the card and says why", async () => {
    relayPost.mockRejectedValue(new Error("Only the owner or an Admin can hide the Removal offer"));
    relayGet.mockResolvedValue(READ);
    show(removal(), offer());
    fireEvent.click(screen.getByRole("button", { name: CTA }));
    fireEvent.click(await within(await screen.findByRole("dialog")).findByRole("button", { name: "Not now" }));
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(cta()).toBeTruthy();
  });
});
