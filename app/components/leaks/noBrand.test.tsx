import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { cleanup, fireEvent, screen, within } from "@testing-library/react";

vi.mock("@/lib/relay", async (importOriginal) => {
  const real = await importOriginal<typeof import("@/lib/relay")>();
  return { ...real, relay: { get: vi.fn(), put: vi.fn(), post: vi.fn(), delete: vi.fn() } };
});
vi.mock("@/hooks/useEmployeeKey", () => ({ useEmployeeKey: () => "emp-1", usePrincipalId: () => "owner-1" }));

import { DeleteWatch } from "@/components/leaks/DeleteWatch";
import { LeakDisclaimer } from "@/components/leaks/LeakDisclaimer";
import { RemovalArea, RemovalCta } from "@/components/leaks/RemovalArea";
import { showRemovalArea, type Removal, type RemovalOffer } from "@/components/leaks/removalOffer";
import { IfConfirmHost } from "@/components/ui/ifConfirm";
import { relay } from "@/lib/relay";
import { renderWithProviders } from "@/test-utils";

const BRAND = "Acme Removal";
const relayGet = relay.get as unknown as Mock;
const OFFER: RemovalOffer & { brand: string } = { brand: BRAND, contact_url: "https://removal.example/contact", angle: "came_back", n: 2 };
const removal = (over: Partial<Removal> = {}): Removal =>
  ({ status: "none", view: "offer", notices_updated_at: "2026-11-27T04:05:00Z", stale: false, counts: null, offer_snoozed_until: null, ...over });
const SCENES = { google: [], google_images: [], mega: [], forum: [], x: [] };

const noBrand = () => {
  const body = document.body;
  expect(body.textContent).not.toContain(BRAND);
  expect(body.querySelector("[data-brand]")).toBeNull();
  for (const el of body.querySelectorAll("*")) {
    for (const a of el.getAttributeNames()) expect(el.getAttribute(a)).not.toContain(BRAND);
  }
};

beforeEach(() => {
  for (const m of Object.values(relay) as Mock[]) m.mockReset();
  relayGet.mockResolvedValue({ offer: OFFER, preview_leak: null, video: null, scenes: SCENES, last_checked_at: null,
    counts: { live: 14, cached: 5, gone: 3, listed: 4, not_checked: 0 } });
  window.localStorage.clear();
});
afterEach(() => cleanup());

describe("the removal brand never renders", () => {
  it.each([
    ["offer", removal(), OFFER],
    ["starting", removal({ status: "pending", view: "starting" }), null],
    ["track", removal({ status: "active", view: "track", counts: { noticed: 3, gone_after_notice: 2, live_after_notice: 1 } }), null],
    ["past", removal({ status: "former", view: "past", counts: { noticed: 1, gone_after_notice: 1, live_after_notice: 0 } }), OFFER],
  ] as const)("the %s card", (_, r, o) => {
    renderWithProviders(<>{showRemovalArea(r, o) && <RemovalArea name="Mia Vale" removal={r} />}
      <RemovalCta previews={false} creatorId="acc-a" scopeAccountId={null} name="Mia Vale" removal={r} offer={o} open={false} onOpen={() => {}} /></>);
    noBrand();
  });

  it("the Start removal popup", async () => {
    function Cta() {
      const [open, setOpen] = useState(false);
      return <RemovalCta previews={false} creatorId="acc-a" scopeAccountId={null} name="Mia Vale" removal={removal()} offer={OFFER} open={open} onOpen={setOpen} />;
    }
    renderWithProviders(<Cta />);
    fireEvent.click(screen.getByRole("button", { name: "Contact us to start removal" }));
    const d = await screen.findByRole("dialog", { name: "Start removal for Mia Vale" });
    await within(d).findByRole("link", { name: "Message the Removal team" });
    noBrand();
  });

  it("the disclaimer", () => {
    renderWithProviders(<LeakDisclaimer previews onClose={() => {}} />);
    expect(screen.getByRole("dialog", { name: "Before you read these results" })).toBeTruthy();
    noBrand();
  });

  it("the delete confirm", async () => {
    renderWithProviders(<><DeleteWatch creatorId="acc-a" scopeAccountId={null} name="Mia Vale" onDeleted={() => {}} /><IfConfirmHost /></>);
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    expect((await screen.findByRole("dialog", { name: "Confirm" })).textContent).toContain("the Removal team");
    noBrand();
  });
});
