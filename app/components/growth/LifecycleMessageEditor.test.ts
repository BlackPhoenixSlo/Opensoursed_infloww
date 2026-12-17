import { expiredNote } from "@/components/growth/LifecycleMessageEditor";
import { copyPlatformName, type Platform } from "@/lib/platform";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createElement } from "react";
import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";

vi.mock("@/lib/relay", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/lib/relay")>();
  return { ...mod, relay: { ...mod.relay, get: vi.fn(), put: vi.fn() } };
});

const platformOf = vi.hoisted(() => ({ current: "onlyfans" as string | null }));
vi.mock("@/hooks/useCan", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/hooks/useCan")>(),
  useAccountPlatform: () => platformOf.current,
}));

import { relay } from "@/lib/relay";
import { WithEditorSave } from "@/test-utils";

import type { LifecycleKind } from "@/hooks/useLifecycleMessageConfig";

import { DelayedWelcomeEditor } from "./DelayedWelcomeEditor";
import LifecycleMessageEditor from "./LifecycleMessageEditor";
import PurchaseFollowupEditor from "./PurchaseFollowupEditor";
import { badDelay, cleanFollowUps } from "./lifecycleForm";

const editorSave = (el: ReturnType<typeof createElement>) => createElement(WithEditorSave, null, el);

const WEEK = 7 * 24 * 60;

describe("badDelay", () => {
  it.each([
    ["", "", false],
    ["   ", "abc", false],
    ["hi", "", true],
    ["hi", "0", true],
    ["hi", "-5", true],
    ["hi", "abc", true],
    ["hi", "1.5", true],
    ["hi", "1", false],
    ["hi", " 5 ", false],
    ["hi", String(WEEK), false],
    ["hi", String(WEEK + 1), true],
    ["hi", "1e3", false],
  ])("text %j delay %j -> %s", (text, delay, bad) => {
    expect(badDelay({ text, delay })).toBe(bad);
  });
});

describe("cleanFollowUps", () => {
  it("empty -> []", () => {
    expect(cleanFollowUps([])).toEqual([]);
  });

  it("drops blank steps, trims text, keeps order", () => {
    expect(cleanFollowUps([
      { text: " first ", delay: "5" },
      { text: "", delay: "10" },
      { text: "  \n ", delay: "15" },
      { text: "second", delay: "60" },
      { text: "third\t", delay: "1" },
    ])).toEqual([
      { text: "first", delay_minutes: 5 },
      { text: "second", delay_minutes: 60 },
      { text: "third", delay_minutes: 1 },
    ]);
  });

  it("does not validate the delay (badDelay gates the save)", () => {
    expect(cleanFollowUps([{ text: "x", delay: "abc" }])).toEqual([{ text: "x", delay_minutes: Number.NaN }]);
  });
});

describe("LifecycleMessageEditor feeds the GET refusal into the switch", () => {
  const get = relay.get as unknown as Mock;
  const put = relay.put as unknown as Mock;
  const EXTRAS = { media_ids: [], price_cents: 0, starts_at: null, ends_at: null, unsend_minutes: 0, frequency: "once" };
  const config = (enabled: boolean, discounted = false) => ({ enabled, text: "hi", hours: 24,
    messages: discounted ? [{ variants: ["hi"], follow_ups: [], discount: { percent: 10, months: 1 } }] : [], ...EXTRAS });
  const serve = (enabled: boolean, refusal: string | null, discounted = false, buyers: object = { window_days: 7, buyers: [] }) => get.mockImplementation((p: string) => {
    if (p.startsWith("/admin/lifecycle-message-config/buyers")) return Promise.resolve(buyers);
    if (p.startsWith("/admin/lifecycle-message-config")) {
      return Promise.resolve({ account_id: "acc", kind: "expiry_message", config: config(enabled, discounted), defaults: config(false), refusal });
    }
    return Promise.resolve({ subscribePrice: 9.99 });
  });
  const mount = (kind: LifecycleKind = "expiry_message") => render(createElement(QueryClientProvider,
    { client: new QueryClient({ defaultOptions: { queries: { retry: false } } }) },
    editorSave(createElement(LifecycleMessageEditor, { accountId: "acc", kind, onTouched: () => {} }))));
  afterEach(() => { cleanup(); vi.clearAllMocks(); platformOf.current = "onlyfans"; });

  it("Fansly, off: the switch is disabled with not on this platform", async () => {
    serve(false, "platform_lacks:renewal_state");
    mount();
    expect(await screen.findByText("Nearing expiry: not on this platform")).toBeTruthy();
    expect((screen.getByRole("switch", { name: "On" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it.each<[string, boolean, string | null, boolean]>([
    ["refused, off: the discount switch is greyed", false, "platform_lacks:renewal_state", true],
    ["refused, stored on: it can still be switched off", true, "platform_lacks:renewal_state", false],
    ["no refusal: the discount switch is live", false, null, false],
  ])("%s", async (_, discounted, refusal, disabled) => {
    serve(false, refusal, discounted);
    mount();
    const sw = await screen.findByRole("switch", { name: "Give a renewal discount of" }) as HTMLButtonElement;
    expect(sw.disabled).toBe(disabled);
  });

  it("Fansly, stored on: switched off it saves off", async () => {
    serve(true, "platform_lacks:renewal_state");
    put.mockResolvedValue({});
    mount();
    const sw = await screen.findByRole("switch", { name: "On" }) as HTMLButtonElement;
    expect(sw.disabled).toBe(false);
    expect((screen.getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(sw);
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Save" })); });
    await waitFor(() => expect(put).toHaveBeenCalledTimes(1));
    expect(put.mock.calls[0][1]).toMatchObject({ kind: "expiry_message", config: { enabled: false } });
  });

  it("Buyers: a EUR Creator's spend reads in EUR", async () => {
    const buyer = { fan_id: 1, username: "f", name: "Fan", message: 1, sent_at: "2026-11-01T00:00:00",
      spent_cents: 20011, purchases: 1, last_purchase_at: "2026-11-02T00:00:00" };
    serve(false, null, false, { window_days: 7, buyers: [buyer], currency: "EUR" });
    mount();
    expect(await screen.findByText("€200.11")).toBeTruthy();
  });

  it("OnlyFans control: no refusal, the switch turns on", async () => {
    serve(false, null);
    mount();
    const sw = await screen.findByRole("switch", { name: "On" }) as HTMLButtonElement;
    expect(sw.disabled).toBe(false);
    expect(screen.queryByText(/not on this platform/)).toBeNull();
  });

  const NOTICE = /this one skips for that fan/;

  it("Fanvue, native trigger: the notice shows and the switch still turns on and saves", async () => {
    platformOf.current = "fanvue";
    serve(false, null);
    put.mockResolvedValue({});
    mount();
    expect(await screen.findByRole("status")).toHaveProperty("textContent",
      "If Fanvue's own expiry message is on, this one skips for that fan.");
    const sw = screen.getByRole("switch", { name: "On" }) as HTMLButtonElement;
    expect(sw.disabled).toBe(false);
    fireEvent.click(sw);
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Save" })); });
    await waitFor(() => expect(put).toHaveBeenCalledTimes(1));
    expect(put.mock.calls[0][1]).toMatchObject({ kind: "expiry_message", config: { enabled: true } });
  });

  it("Fanvue, native trigger with a platform refusal: no notice beside the refused switch", async () => {
    platformOf.current = "fanvue";
    serve(false, "platform_lacks:renewal_state");
    mount();
    await screen.findByText("Nearing expiry: not on Fanvue");
    expect(screen.queryByText(NOTICE)).toBeNull();
  });

  it("Fanvue, trigger with no native answer (expired): no notice", async () => {
    platformOf.current = "fanvue";
    serve(false, null);
    mount("expired_message");
    await screen.findByRole("switch", { name: "On" });
    expect(screen.queryByText(NOTICE)).toBeNull();
  });

  it("OnlyFans, native-on-Fanvue trigger: no notice", async () => {
    serve(false, null);
    mount();
    await screen.findByRole("switch", { name: "On" });
    expect(screen.queryByText(NOTICE)).toBeNull();
  });
});

describe("the purchase editor shows the notice; the welcome editor keeps only its own refusal", () => {
  const get = relay.get as unknown as Mock;
  const EXTRAS = { media_ids: [], price_cents: 0, starts_at: null, ends_at: null, unsend_minutes: 0 };
  beforeEach(() => get.mockImplementation((p: unknown) => {
    if (typeof p !== "string") return Promise.resolve({});
    if (p.startsWith("/admin/automation-rules")) return Promise.resolve({ rules: [] });
    if (p.startsWith("/admin/purchase-followup-config")) {
      const c = { enabled: false, text: "Thanks", ...EXTRAS, frequency: "every", delay_range: [1, 3] };
      return Promise.resolve({ account_id: "acc", defaults: c, config: c });
    }
    return Promise.resolve({});
  }));
  const mount = (el: ReturnType<typeof createElement>) => render(createElement(QueryClientProvider,
    { client: new QueryClient({ defaultOptions: { queries: { retry: false } } }) }, editorSave(el)));
  afterEach(() => { cleanup(); vi.clearAllMocks(); platformOf.current = "onlyfans"; });

  it.each([
    ["fanvue", 1, "If Fanvue's own purchase message is on, this one skips for that fan."],
    ["onlyfans", 0, null],
  ] as const)("%s", async (platform, welcome, purchase) => {
    platformOf.current = platform;
    mount(createElement(DelayedWelcomeEditor, { accountId: "acc", onTouched: () => {} }));
    await screen.findByRole("switch", { name: "Enabled" });
    expect(screen.queryAllByText(/own welcome message is on, this one skips/)).toHaveLength(welcome);
    expect(screen.queryByRole("status")).toBeNull();
    cleanup();
    mount(createElement(PurchaseFollowupEditor, { accountId: "acc", onTouched: () => {} }));
    await screen.findByRole("heading", { name: "Message on purchase" });
    expect(screen.queryByRole("status")?.textContent ?? null).toBe(purchase);
  });
});

describe("Lifecycle copy names the Creator's platform", () => {
  it.each<[string, (p: string) => string, Platform, string]>([
    ["expired note", expiredNote, "onlyfans", " The fan is followed first, unless his profile is paid. OnlyFans may still refuse a message to a fan whose subscription ended."],
    ["expired note", expiredNote, "privacy", " The fan is followed first, unless his profile is paid. privacy.com.br may still refuse a message to a fan whose subscription ended."],
  ])("%s on %s", (_name, text, p, want) => {
    expect(text(copyPlatformName(p))).toBe(want);
  });
});
