import { bundlesUnreachable } from "@/components/growth/SubscriptionBundles";
import { copyPlatformName, type Platform } from "@/lib/platform";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

vi.mock("@/lib/relay", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/lib/relay")>();
  return { ...mod, relay: { ...mod.relay, get: vi.fn(), put: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn() } };
});

import SubscriptionBundles from "@/components/growth/SubscriptionBundles";
import { relay, RelayError } from "@/lib/relay";

const fx = JSON.parse(readFileSync(resolve(__dirname, "../../lib/__fixtures__/of/settings-bundles.json"), "utf8"));
const get = relay.get as unknown as Mock;
const post = relay.post as unknown as Mock;
const put = relay.put as unknown as Mock;
const del = relay.delete as unknown as Mock;

let client: QueryClient;
let me: Record<string, unknown>;
beforeEach(() => {
  client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 }, mutations: { retry: false } } });
  me = structuredClone(fx.me);
  [get, post, put, del].forEach((m) => m.mockReset());
  get.mockImplementation((path: string) =>
    Promise.resolve(path === "/api/of/v2/users/me" ? me : path === "/api/of/v2/users/me/settings" ? fx.settings : {}));
  post.mockResolvedValue({});
  put.mockResolvedValue({});
  del.mockResolvedValue({});
  vi.spyOn(window, "confirm").mockReturnValue(true);
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

const mount = () => render(<QueryClientProvider client={client}><SubscriptionBundles accountId="a1" /></QueryClientProvider>);
const rows = () => document.querySelectorAll("[data-bundle-row]");
const addButton = () => screen.getByRole("button", { name: "Add bundle" });


function choose(combobox: HTMLElement, option: string) {
  fireEvent.click(combobox);
  fireEvent.click(within(screen.getByRole("listbox")).getByRole("option", { name: option }));
}
function optionsOf(combobox: HTMLElement) {
  fireEvent.click(combobox);
  const names = within(screen.getByRole("listbox")).getAllByRole("option").map((o) => o.textContent);
  fireEvent.click(combobox);
  return names;
}

describe("SubscriptionBundles", () => {
  it("lists users/me's bundles worded as OF's rows, read for the picked account", async () => {
    mount();
    await waitFor(() => expect(rows()).toHaveLength(2));
    expect(rows()[0].textContent).toContain("$25.47 USD");
    expect(rows()[0].textContent).toContain("total for 3 months");
    expect(rows()[0].textContent).toContain("-15%");
    expect(rows()[1].textContent).not.toContain("%");
    expect(get).toHaveBeenCalledWith("/api/of/v2/users/me", { accountId: "a1", priority: "background" }, expect.any(AbortSignal));
    expect(screen.getByText("Offer several months of subscription as a discounted bundle.")).toBeTruthy();
  });

  it("adds a bundle with OF's {discount, duration}, offering only the lengths left", async () => {
    mount();
    await waitFor(() => expect((addButton() as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(addButton());
    expect(optionsOf(screen.getByRole("combobox", { name: "Discount duration" }))).toEqual(["12 months"]);
    choose(screen.getByRole("combobox", { name: "Discount percent" }), `${fx.create.form.discount}% discount`);
    expect(screen.getByText(`Promotional subscription $${fx.create.amount.toFixed(2)} for 12 months.`)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith(fx.create.relay.path, fx.create.relay.body, { accountId: "a1" }));
  });

  it("edits a bundle with OF's PUT /{id} {discount, duration}", async () => {
    mount();
    await waitFor(() => expect(rows()).toHaveLength(2));
    fireEvent.click(within(rows()[0] as HTMLElement).getByRole("button", { name: "Edit" }));
    choose(screen.getByRole("combobox", { name: "Discount percent" }), "10% discount");
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(put).toHaveBeenCalledWith(fx.edit.relay.path, fx.edit.relay.body, { accountId: "a1" }));
  });

  it("deletes after OF's confirm and shows OF's own error when it fails", async () => {
    del.mockRejectedValueOnce(new RelayError(fx.error.status, fx.error.body, "upstream 400"));
    mount();
    await waitFor(() => expect(rows()).toHaveLength(2));
    fireEvent.click(within(rows()[1] as HTMLElement).getByRole("button", { name: "Delete" }));
    expect(window.confirm).toHaveBeenCalledWith("Are you sure you want to delete this subscription bundle?");
    await waitFor(() => expect(del).toHaveBeenCalledWith(fx.delete.relay.path, { accountId: "a1" }));
    expect(await screen.findByRole("alert")).toHaveProperty("textContent", fx.error.message);
  });

  it("disables Add bundle on a free page and once every length has a bundle", async () => {
    me = { ...me, subscribePrice: 0 };
    const { unmount } = mount();
    await waitFor(() => expect(rows()).toHaveLength(2));
    expect((addButton() as HTMLButtonElement).disabled).toBe(true);
    unmount();
    client.clear();
    me = { ...structuredClone(fx.me), subscriptionBundles: [...fx.me.subscriptionBundles, { id: 900003, discount: 10, duration: 12, price: 107.89 }] };
    mount();
    await waitFor(() => expect(rows()).toHaveLength(3));
    await waitFor(() => expect(addButton().getAttribute("title")).toBe("Every bundle length already has a bundle"));
    expect((addButton() as HTMLButtonElement).disabled).toBe(true);
  });
});

describe("Bundles copy names the Creator's platform", () => {
  it.each<[string, (p: string) => string, Platform, string]>([
    ["unreachable", bundlesUnreachable, "onlyfans", "OnlyFans not reachable — bundles can't be read."],
    ["unreachable", bundlesUnreachable, "privacy", "privacy.com.br not reachable — bundles can't be read."],
  ])("%s on %s", (_name, text, p, want) => {
    expect(text(copyPlatformName(p))).toBe(want);
  });
});
