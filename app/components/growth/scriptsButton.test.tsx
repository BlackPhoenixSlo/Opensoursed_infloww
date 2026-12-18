import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

import type { PickedTemplate } from "@/components/chat/pickedTemplate";

vi.mock("@/lib/relay", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/lib/relay")>();
  return { ...mod, relay: { ...mod.relay, get: vi.fn(), put: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn() } };
});
vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn(), back: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/growth/smart-messages",
  useSearchParams: () => new URLSearchParams(),
}));
const picked: { t: PickedTemplate | null } = { t: null };
vi.mock("@/components/chat/LazyTemplatePicker", () => ({
  LazyTemplatePicker: ({ onPick }: { onPick: (t: PickedTemplate) => void }) => (
    <button type="button" onClick={() => picked.t && onPick(picked.t)}>Scripts</button>
  ),
}));
vi.mock("@/components/ui/ifConfirm", () => ({ ifConfirm: vi.fn() }));

import { DelayedWelcomeEditor } from "@/components/growth/DelayedWelcomeEditor";
import LifecycleMessageEditor from "@/components/growth/LifecycleMessageEditor";
import PurchaseFollowupEditor from "@/components/growth/PurchaseFollowupEditor";
import { ifConfirm } from "@/components/ui/ifConfirm";
import { relay } from "@/lib/relay";
import { WithEditorSave } from "@/test-utils";

import { SCRIPT_REPLACE_ASK } from "./scriptInsert";

const get = relay.get as unknown as Mock;
const confirm = ifConfirm as unknown as Mock;
const NONE = { media_ids: [] as number[], price_cents: 0, starts_at: null, ends_at: null, unsend_minutes: 0 };
const SET = { ...NONE, media_ids: [11, 12], price_cents: 2000 };
const acc = (p: string) => new URLSearchParams(p.split("?")[1] ?? "").get("account_id") ?? "";

let extras = NONE;
beforeEach(() => {
  get.mockImplementation((p: string) => {
    if (p.startsWith("/admin/purchase-followup-config")) {
      const c = { enabled: false, text: "Thanks", ...extras, frequency: "every", delay_range: [1, 3] };
      return Promise.resolve({ account_id: acc(p), defaults: c, config: c });
    }
    if (p.startsWith("/admin/lifecycle-message-config/buyers")) return Promise.resolve({ window_days: 7, buyers: [] });
    if (p.startsWith("/admin/lifecycle-message-config")) {
      const c = { enabled: false, text: "Happy birthday", hours: null, messages: [], ...extras, frequency: "once" };
      return Promise.resolve({ account_id: acc(p), kind: "birthday_message", defaults: c, config: c });
    }
    if (p.startsWith("/admin/automation-rules")) {
      return Promise.resolve({ rules: [{
        id: 7, kind: "send_welcome", account_id: acc(p), is_enabled: false, every_seconds: 300,
        payload: { message: "Welcome", ...extras },
      }] });
    }
    return Promise.resolve({});
  });
  picked.t = {
    source: "local", text: " XO", displayText: " XO", mediaCount: 1, price: 9, lockedText: false, isWelcome: false,
    media: [{ id: 55, type: "photo" }], previews: [], taggedUsers: [],
  } as PickedTemplate;
});
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  extras = NONE;
});

const noop = () => {};
const EDITORS = [
  ["lifecycle", () => <LifecycleMessageEditor accountId="acc-1" kind="birthday_message" onTouched={noop} />, "lm-birthday_message-text-0", "lm-birthday_message-price"],
  ["welcome", () => <DelayedWelcomeEditor accountId="acc-1" onTouched={noop} />, "dw-message-0", "dw-price"],
  ["purchase", () => <PurchaseFollowupEditor accountId="acc-1" onTouched={noop} />, "pf-text", "pf-price"],
] as const;

async function mount(editor: () => React.ReactElement, textId: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><WithEditorSave>{editor()}</WithEditorSave></QueryClientProvider>);
  const button = await screen.findByRole("button", { name: "Scripts" });
  await waitFor(() => expect(save()).not.toBeDisabled());
  const ta = document.getElementById(textId) as HTMLTextAreaElement;
  const before = ta.value;
  ta.setSelectionRange(before.length, before.length);
  button.focus();
  await act(async () => { fireEvent.click(button); });
  return { before, ta, button };
}

const save = () => screen.getByRole("button", { name: "Save" });
const tick = () => act(() => new Promise((r) => setTimeout(r, 20)));

const price = (id: string) => (document.getElementById(id) as HTMLInputElement).value;

describe.each(EDITORS)("Scripts pick in %s", (_, editor, textId, priceId) => {
  it("empty trigger: text + media + price fill, no question", async () => {
    const { before, ta } = await mount(editor, textId);
    expect(ta.value).toBe(`${before} XO`);
    expect(confirm).not.toHaveBeenCalled();
    expect(price(priceId)).toBe("9");
    expect(screen.getByText("1 of 1 selected as PPV")).toBeTruthy();
  });

  it("set trigger, Yes: replaces media + price", async () => {
    extras = SET;
    confirm.mockResolvedValue(true);
    const { before, ta } = await mount(editor, textId);
    expect(confirm).toHaveBeenCalledWith(SCRIPT_REPLACE_ASK, expect.anything());
    expect(ta.value).toBe(`${before} XO`);
    expect(price(priceId)).toBe("9");
    expect(screen.getByText("1 of 1 selected as PPV")).toBeTruthy();
  });

  it("priced script without media keeps its price and blocks save", async () => {
    picked.t = { ...picked.t!, media: [], mediaCount: 0 };
    await mount(editor, textId);
    expect(confirm).not.toHaveBeenCalled();
    expect(price(priceId)).toBe("9");
    expect(screen.getByText("Add media to set a price")).toBeTruthy();
    expect(save()).toBeDisabled();
  });

  it("focus stays put while the confirm is open, then lands after the script", async () => {
    extras = SET;
    let answer: (ok: boolean) => void = noop;
    confirm.mockReturnValue(new Promise<boolean>((r) => { answer = r; }));
    const { before, ta, button } = await mount(editor, textId);
    await tick();
    expect(document.activeElement).toBe(button);
    await act(async () => { answer(false); });
    await tick();
    expect(document.activeElement).toBe(ta);
    expect(ta.selectionStart).toBe(`${before} XO`.length);
  });

  it("set trigger, No: text only", async () => {
    extras = SET;
    confirm.mockResolvedValue(false);
    const { before, ta } = await mount(editor, textId);
    expect(confirm).toHaveBeenCalledTimes(1);
    expect(ta.value).toBe(`${before} XO`);
    expect(price(priceId)).toBe("20");
    expect(screen.getByText("2 of 2 selected as PPV")).toBeTruthy();
  });
});
