import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

const { relayGet, relayPut } = vi.hoisted(() => ({ relayGet: vi.fn(), relayPut: vi.fn() }));
vi.mock("@/lib/relay", async (orig) => ({
  SALARY_FREQUENCIES: (await orig<typeof import("@/lib/relay")>()).SALARY_FREQUENCIES,
  relay: { get: relayGet, post: vi.fn(), put: relayPut, patch: vi.fn(), del: vi.fn() },
}));
vi.mock("@/hooks/useAccounts", () => ({
  useAccountLabel: (id?: string | null) => id ?? "",
  useAccounts: () => ({ isSuccess: true, isPending: false, isLoading: false, isError: false, data: { accounts: [], active_account_id: null } }),
}));
vi.mock("@/hooks/useFan", () => ({
  useFan: () => ({ data: { id: 7, tags: [], custom_nickname: null, notes: null }, isLoading: false, update: { mutate: vi.fn(), isPending: false } }),
}));
vi.mock("@/hooks/useMassExclude", () => ({
  useMassExclude: () => ({ isOn: false, isLoading: false, toggle: vi.fn() }),
}));
vi.mock("@/hooks/useFanInsights", () => ({ useFanInsights: () => ({ data: undefined }) }));
vi.mock("@/hooks/useFanPpvHistory", () => ({
  useFanPpvHistory: () => ({ data: { items: [], summary: null, currency: "USD" }, isLoading: false }),
}));
vi.mock("@/hooks/useFanChatMedia", () => ({
  useFanChatMedia: () => ({ data: { pages: [] }, isLoading: false, fetchNextPage: vi.fn(), hasNextPage: false }),
}));
vi.mock("./PersonaClaims", () => ({ PersonaClaims: () => null }));
const session = vi.hoisted(() => ({ chatterOnly: false }));
vi.mock("@/lib/session", async (orig) => ({ ...(await orig<typeof import("@/lib/session")>()), isChatterOnly: () => session.chatterOnly }));

import { useSaveAccountConfig } from "@/hooks/useAccountConfig";
import { onNotice, type Notice } from "@/lib/notices";
import { FanDrawer } from "./FanDrawer";

const ACCT = "101";
const CHAT = {
  withUser: { id: 7, name: "Fan Seven", username: "fan7", avatar: null, displayName: "", notice: "" },
} as never;

let config: Record<string, unknown>;
let template: string;
const cfgGets = () => relayGet.mock.calls.filter(([p]) => String(p).startsWith("/admin/account-config")).length;

let qc: QueryClient;
function Wrap({ children }: { children: ReactNode }) {
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
}

function OtherSave() {
  const save = useSaveAccountConfig(ACCT);
  return <button type="button" onClick={() => save.mutate({ ...config, persona: "Saved elsewhere" } as never)}>other save</button>;
}

const drawer = (props: { open?: boolean; accountId?: string } = {}, extra?: ReactNode) =>
  <><FanDrawer open={props.open ?? true} onClose={vi.fn()} accountId={props.accountId ?? ACCT} fanId={7} chat={CHAT} />{extra}</>;

async function openNotes(extra?: ReactNode) {
  const user = userEvent.setup();
  const view = render(drawer({}, extra), { wrapper: Wrap });
  await user.click(await screen.findByRole("tab", { name: "Notes" }));
  const box = await screen.findByRole("textbox", { name: "Creator notes" });
  return { user, box: box as HTMLTextAreaElement, view };
}

const notesBox = () => screen.getByRole("textbox", { name: "Creator notes" }) as HTMLTextAreaElement;

function holdNextPut() {
  let land!: () => void;
  relayPut.mockImplementationOnce((_p: string, body: { config: Record<string, unknown> }) => new Promise((res) => {
    land = () => { config = { ...body.config }; res({ account_id: ACCT, config: body.config }); };
  }));
  return () => act(() => land());
}

beforeEach(() => {
  session.chatterOnly = false;
  vi.stubGlobal("matchMedia", (q: string) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} }));
  qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  config = { persona: "Mia", model_notes: "Name: Mia\nTimezone: GMT+3", daily_cost_cap_cents: 500 };
  template = "Name:\nTimezone:";
  relayGet.mockReset();
  relayPut.mockReset();
  relayGet.mockImplementation((path: string) => {
    if (path.startsWith("/admin/account-config")) {
      return Promise.resolve({ account_id: ACCT, config: { ...config }, model_notes_template: template });
    }
    if (path === "/api/of/v2/users/me") return Promise.resolve({ id: Number(ACCT), avatar: "https://cdn.test/creator.jpg" });
    return Promise.resolve({});
  });
  relayPut.mockImplementation((_p: string, body: { config: Record<string, unknown> }) =>
    Promise.resolve({ account_id: ACCT, config: body.config }));
});
afterEach(() => { cleanup(); qc.clear(); window.localStorage.clear(); });

describe("FanDrawer Notes tab: Creator notes", () => {
  it("heads Creator notes with the creator's avatar; one textarea holds the Model info, no — card", async () => {
    const { box } = await openNotes();
    const pane = screen.getByRole("dialog", { name: "Fan insights" });
    const head = within(pane).getByRole("heading", { level: 2 });
    expect(head.textContent).toBe("Creator notes");
    await waitFor(() => expect(head.closest("header")!.querySelector("img")?.getAttribute("src")).toContain("creator.jpg"));
    expect(box.value).toBe("Name: Mia\nTimezone: GMT+3");
    expect(box.maxLength).toBe(1000);
    expect(within(screen.getByRole("tabpanel")).queryByText("—")).toBeNull();
  });

  it("empty Model info prefills the template", async () => {
    config.model_notes = "";
    const { box } = await openNotes();
    expect(box.value).toBe("Name:\nTimezone:");
  });

  it("blur after an edit refetches the config and PUTs it once with only model_notes changed", async () => {
    const { user, box } = await openNotes();
    config = { ...config, persona: "Owner changed this", audience_mode: "list" };
    const before = cfgGets();
    await user.clear(box);
    await user.type(box, "Name: Mia\nPets: cat");
    await user.tab();
    await waitFor(() => expect(relayPut).toHaveBeenCalledTimes(1));
    expect(cfgGets()).toBeGreaterThan(before);
    const [path, body, ctx] = relayPut.mock.calls[0];
    expect(path).toBe("/admin/account-config");
    expect(body).toEqual({
      account_id: ACCT,
      config: { persona: "Owner changed this", audience_mode: "list", model_notes: "Name: Mia\nPets: cat" },
    });
    expect(ctx).toEqual({ cellAccountId: ACCT });
  });

  it("a blur while another save is in flight waits for it, then PUTs once carrying its change", async () => {
    let land!: () => void;
    relayPut.mockImplementationOnce((_p: string, body: { config: Record<string, unknown> }) => new Promise((res) => {
      land = () => { config = { ...body.config }; res({ account_id: ACCT, config: body.config }); };
    }));
    const { user, box } = await openNotes(<OtherSave />);
    await user.click(screen.getByRole("button", { name: "other save" }));
    await waitFor(() => expect(relayPut).toHaveBeenCalledTimes(1));
    await user.type(box, "!");
    await user.tab();
    await new Promise((r) => setTimeout(r, 20));
    expect(relayPut).toHaveBeenCalledTimes(1);
    land();
    await waitFor(() => expect(relayPut).toHaveBeenCalledTimes(2));
    const notesPuts = relayPut.mock.calls.filter(([, b]) => String(b.config.model_notes).endsWith("!"));
    expect(notesPuts).toHaveLength(1);
    expect(notesPuts[0][1].config).toMatchObject({ persona: "Saved elsewhere", model_notes: "Name: Mia\nTimezone: GMT+3!" });
  });

  it.each([
    ["the drawer closes (Escape on a phone)", { open: false }],
    ["the chat switches to another creator", { accountId: "202" }],
  ])("an unsaved edit is saved to its own creator when %s", async (_name, next) => {
    const { box, view } = await openNotes();
    fireEvent.change(box, { target: { value: "Name: Mia\nKids: No" } });
    view.rerender(drawer(next));
    await waitFor(() => expect(relayPut).toHaveBeenCalledTimes(1));
    const [, body, ctx] = relayPut.mock.calls[0];
    expect(body).toMatchObject({ account_id: ACCT, config: { model_notes: "Name: Mia\nKids: No" } });
    expect(ctx).toEqual({ cellAccountId: ACCT });
    expect(relayGet.mock.calls.some(([p]) => p === `/admin/account-config?account_id=${ACCT}`)).toBe(true);
  });

  it("editing back to the stored text before the first save lands still saves it", async () => {
    const land = holdNextPut();
    const { box } = await openNotes();
    fireEvent.change(box, { target: { value: "B" } });
    fireEvent.blur(box);
    await waitFor(() => expect(relayPut).toHaveBeenCalledTimes(1));
    fireEvent.change(box, { target: { value: "Name: Mia\nTimezone: GMT+3" } });
    fireEvent.blur(box);
    await land();
    await waitFor(() => expect(relayPut).toHaveBeenCalledTimes(2));
    expect(relayPut.mock.calls[1][1].config.model_notes).toBe("Name: Mia\nTimezone: GMT+3");
  });

  it("reopening Notes while a save is pending shows the saved text once it lands", async () => {
    const land = holdNextPut();
    const { user, box } = await openNotes();
    fireEvent.change(box, { target: { value: "Name: Mia\nPets: cat" } });
    fireEvent.blur(box);
    await waitFor(() => expect(relayPut).toHaveBeenCalledTimes(1));
    await user.click(screen.getByRole("tab", { name: "Sales" }));
    await user.click(screen.getByRole("tab", { name: "Notes" }));
    await waitFor(() => expect(notesBox().value).toBe("Name: Mia\nTimezone: GMT+3"));
    await land();
    await waitFor(() => expect(notesBox().value).toBe("Name: Mia\nPets: cat"));
    expect(relayPut).toHaveBeenCalledTimes(1);
  });

  it("an unchanged blur makes no call", async () => {
    const { user, box } = await openNotes();
    await user.click(box);
    await user.tab();
    await new Promise((r) => setTimeout(r, 20));
    expect(relayPut).not.toHaveBeenCalled();
  });

  it("a failed save shows its error under the notes", async () => {
    relayPut.mockRejectedValue(new Error("save blew up"));
    const { user, box } = await openNotes();
    await user.type(box, "!");
    await user.tab();
    expect(await within(screen.getByRole("tabpanel")).findByText("save blew up")).toBeTruthy();
  });

  it("a chatter sees the notes read-only and nothing saves, on blur or close", async () => {
    session.chatterOnly = true;
    const { box, view } = await openNotes();
    expect(box.readOnly).toBe(true);
    fireEvent.change(box, { target: { value: "Name: Hacked" } });
    fireEvent.blur(box);
    view.rerender(drawer({ open: false }));
    await new Promise((r) => setTimeout(r, 20));
    expect(relayPut).not.toHaveBeenCalled();
  });

  it("a failed save after the drawer closes raises a notice", async () => {
    const seen: Notice[] = [];
    const off = onNotice((n) => seen.push(n));
    relayPut.mockRejectedValue(new Error("save blew up"));
    const { box, view } = await openNotes();
    fireEvent.change(box, { target: { value: "Name: Mia\nKids: No" } });
    view.rerender(drawer({ open: false }));
    await waitFor(() => expect(seen.map((n) => n.text)).toEqual(["Creator notes not saved: save blew up"]));
    off();
  });

  it("after a failed save, typing back to the failed text keeps it and the next blur saves it", async () => {
    relayPut.mockRejectedValueOnce(new Error("save blew up"));
    const { user, box } = await openNotes();
    await user.type(box, "!");
    await user.tab();
    await within(screen.getByRole("tabpanel")).findByText("save blew up");
    await user.type(box, "x{Backspace}");
    await new Promise((r) => setTimeout(r, 20));
    expect(notesBox().value).toBe("Name: Mia\nTimezone: GMT+3!");
    await user.tab();
    await waitFor(() => expect(relayPut).toHaveBeenCalledTimes(2));
    expect(relayPut.mock.calls[1][1].config.model_notes).toBe("Name: Mia\nTimezone: GMT+3!");
  });
});
