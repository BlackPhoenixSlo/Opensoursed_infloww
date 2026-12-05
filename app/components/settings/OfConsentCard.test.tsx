import { afterEach, describe, expect, it, vi, type Mock } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

vi.mock("@/contexts/UserContext", () => ({
  useUser: () => ({ user: { user_id: "1" } }),
  useOptionalUser: () => ({ user: { user_id: "1" } }),
}));
vi.mock("@/lib/relay", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/lib/relay")>();
  return { ...mod, relay: { ...mod.relay, get: vi.fn(), put: vi.fn() } };
});

import { OfConsentCard } from "@/components/settings/OfConsentCard";
import type { OfConsent } from "@/hooks/useOfConsent";
import { ownerAccountsQuery } from "@/lib/ownerAccounts";
import { relay } from "@/lib/relay";

const relayGet = relay.get as unknown as Mock;
const relayPut = relay.put as unknown as Mock;

const view = (over: Partial<OfConsent>): OfConsent => ({
  account_id: "9", auto_accept: false, required: true, changed: null, ...over,
});

function mount(state: OfConsent, platform: string | null = "onlyfans") {
  let cur = state;
  relayGet.mockImplementation(async () => cur);
  relayPut.mockImplementation(async (_p: string, body: { auto_accept: boolean }) => {
    cur = { ...cur, auto_accept: body.auto_accept,
      changed: { enabled: body.auto_accept, user_id: "u", username: "boss", employee_id: 3,
        at: "2026-11-08T10:00:00Z" } };
    return cur;
  });
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  if (platform) qc.setQueryData(ownerAccountsQuery("1").queryKey, { accounts: [{ id: "9", platform }] });
  const wrap = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={qc}>{children}</QueryClientProvider>);
  render(<OfConsentCard accountId="9" />, { wrapper: wrap });
  return qc;
}

afterEach(() => { cleanup(); vi.clearAllMocks(); });

describe("OfConsentCard", () => {
  it.each(["privacy", "fansly"])("skips the consent read before and after the roster identifies %s", async (platform) => {
    const qc = mount(view({}), null);
    await act(async () => {});
    expect(relayGet).not.toHaveBeenCalled();
    await act(async () => {
      qc.setQueryData(ownerAccountsQuery("1").queryKey, { accounts: [{ id: "9", platform }] });
    });
    expect(relayGet).not.toHaveBeenCalled();
    expect(screen.queryByTestId("consent-card")).toBeNull();
  });

  it("shows for a Creator OF never flagged, on by default, with no warning", async () => {
    mount(view({ required: false, auto_accept: true }));
    const box = await screen.findByRole("checkbox", { name: "Auto-accept OnlyFans consent" });
    expect(box).toBeChecked();
    expect(screen.getByText(/On by default/)).toBeTruthy();
    expect(screen.queryByTestId("consent-warn")).toBeNull();
    expect(screen.queryByTestId("consent-who")).toBeNull();
  });

  it("warns above the checkbox while OF wants the consent form", async () => {
    mount(view({}));
    const warn = await screen.findByTestId("consent-warn");
    expect(warn.textContent).toBe("OnlyFans is rejecting media sends: consent form needed");
    const box = screen.getByTestId("consent-box");
    expect(warn.compareDocumentPosition(box) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("one click turns it on, then names who and when", async () => {
    mount(view({}));
    const box = await screen.findByRole("checkbox", { name: "Auto-accept OnlyFans consent" });
    expect(box).not.toBeChecked();
    expect(screen.getByText(/onlyfans\.com\/my\/consent-form/)).toBeTruthy();
    fireEvent.click(box);
    await waitFor(() => expect(relayPut).toHaveBeenCalledWith("/admin/of-consent/9", { auto_accept: true }));
    await waitFor(() => expect(box).toBeChecked());
    expect(screen.getByTestId("consent-who").textContent).toMatch(/^Turned on by boss · /);
  });
});
