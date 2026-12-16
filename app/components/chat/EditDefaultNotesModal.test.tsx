import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

const { relayGet, relayPut, mutate, session } = vi.hoisted(() => ({
  relayGet: vi.fn(), relayPut: vi.fn(), mutate: vi.fn(), session: { chatter: null as null | { id: string } },
}));
vi.mock("@/lib/relay", async (orig) => ({
  ...(await orig<typeof import("@/lib/relay")>()),
  relay: { get: relayGet, post: vi.fn(), delete: vi.fn(), put: relayPut, patch: vi.fn() },
}));
vi.mock("@/contexts/ChatterContext", async (orig) => ({
  ...(await orig<object>()),
  useOptionalChatter: () => (session.chatter ? { chatter: session.chatter } : null),
}));
vi.mock("@/hooks/useAccounts", () => ({
  useAccountLabel: (id?: string | null) => id ?? "",
  useAccounts: () => ({ isSuccess: true, isPending: false, isLoading: false, isError: false, data: { accounts: [], active_account_id: null } }),
}));
vi.mock("@/hooks/useFan", () => ({
  useFan: () => ({ data: { id: 7, tags: [], custom_nickname: null, notes: null }, isLoading: false, update: { mutate, isPending: false } }),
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
vi.mock("@/hooks/useAccountRow", async (orig) => ({ ...(await orig<object>()), useAccountCan: () => true }));

import { DEFAULT_FAN_NOTE } from "@/lib/appliedSettings";
import { FanDrawer } from "./FanDrawer";
import { EditDefaultNotesModal } from "./EditDefaultNotesModal";

const ACCT = "101";
const CHAT = {
  withUser: { id: 7, name: "Fan Seven", username: "fan7", avatar: null, displayName: "", notice: "" },
} as never;
const STORED = { ai_translation: false, prompt: "p" };

let qc: QueryClient;
let template: string | undefined;
function Wrap({ children }: { children: ReactNode }) {
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
}

beforeEach(() => {
  vi.stubGlobal("matchMedia", (q: string) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} }));
  qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  session.chatter = null;
  template = "Age:\nJob:";
  mutate.mockReset();
  relayGet.mockReset();
  relayPut.mockReset();
  relayGet.mockImplementation((path: string) => {
    if (path === "/admin/settings/messaging") return Promise.resolve({ tab: "messaging", config: STORED });
    if (path === "/admin/settings/applied") {
      return Promise.resolve({ messaging: { ai_translation: true, ...(template === undefined ? {} : { default_fan_note: template }) } });
    }
    if (path === "/api/of/v2/users/7") return Promise.resolve({ id: 7, notice: "" });
    return Promise.resolve({});
  });
  relayPut.mockImplementation((path: string, body: { default_fan_note?: string }) => {
    if (path === "/admin/settings/messaging") template = body.default_fan_note;
    return Promise.resolve({ tab: "messaging", config: body });
  });
});
afterEach(() => { cleanup(); qc.clear(); window.localStorage.clear(); });

const modal = (initial = "Age:\nJob:") => {
  const onClose = vi.fn();
  render(<EditDefaultNotesModal initial={initial} onClose={onClose} />, { wrapper: Wrap });
  return { user: userEvent.setup(), onClose, dialog: screen.getByRole("dialog", { name: "Edit default notes" }) };
};
const box = (dialog: HTMLElement) => within(dialog).getByRole("textbox") as HTMLTextAreaElement;

describe("EditDefaultNotesModal", () => {
  it("shows the copy, the template and Cancel / Done", () => {
    const { dialog } = modal();
    expect(within(dialog).getByText("Changes apply only to notes that haven't been manually edited by any user.")).toBeTruthy();
    expect(box(dialog).value).toBe("Age:\nJob:");
    expect(within(dialog).getByRole("button", { name: "Cancel" })).toBeTruthy();
    expect(within(dialog).getByRole("button", { name: "Done" })).toBeTruthy();
  });

  it("Cancel discards the edit without a write", async () => {
    const { user, onClose, dialog } = modal();
    await user.type(box(dialog), "x");
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(onClose).toHaveBeenCalledTimes(1);
    expect(relayPut).not.toHaveBeenCalled();
  });

  it("Done reads the messaging tab, merges the template and PUTs once even on a double click", async () => {
    let land!: () => void;
    relayPut.mockImplementationOnce((_p: string, body: unknown) => new Promise((res) => { land = () => res({ tab: "messaging", config: body }); }));
    const { user, onClose, dialog } = modal();
    await user.clear(box(dialog));
    await user.type(box(dialog), "Age:");
    const done = within(dialog).getByRole("button", { name: "Done" });
    await user.click(done);
    await user.click(done);
    await waitFor(() => expect(relayPut).toHaveBeenCalledTimes(1));
    land();
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
    expect(relayPut.mock.calls).toEqual([["/admin/settings/messaging", { ...STORED, default_fan_note: "Age:" }]]);
  });

  it("a refused save shows the error and stays open", async () => {
    relayPut.mockRejectedValueOnce(new Error("messaging.default_fan_note: must be text of at most 2000 characters"));
    const { user, onClose, dialog } = modal();
    await user.click(within(dialog).getByRole("button", { name: "Done" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("at most 2000 characters");
    expect(onClose).not.toHaveBeenCalled();
  });
});

describe("FanDrawer Notes card default template", () => {
  const drawer = () => render(<FanDrawer open onClose={vi.fn()} accountId={ACCT} fanId={7} chat={CHAT} />, { wrapper: Wrap });
  const notes = () => screen.getByRole("textbox", { name: "Fan notes" }) as HTMLTextAreaElement;

  it("an empty fan note shows the agency template; blur without an edit writes nothing; an edit saves once", async () => {
    const user = userEvent.setup();
    drawer();
    await waitFor(() => expect(notes().value).toBe("Age:\nJob:"));
    await user.click(notes());
    await user.tab();
    expect(mutate).not.toHaveBeenCalled();
    expect(relayPut.mock.calls.filter(([p]) => String(p).includes("/note"))).toEqual([]);
    await user.click(notes());
    await user.type(notes(), " 30");
    await user.tab();
    expect(mutate.mock.calls).toEqual([[{ notes: "Age:\nJob: 30" }]]);
    expect(relayPut.mock.calls.filter(([p]) => String(p).includes("/note"))).toEqual([
      ["/api/of/v2/subscriptions/7/note", { note: "Age:\nJob: 30" }, { accountId: ACCT }],
    ]);
  });

  it("no template until the OF read lands; a late real note then shows and blur writes nothing", async () => {
    let land!: () => void;
    const base = relayGet.getMockImplementation()!;
    relayGet.mockImplementation((path: string, ...rest: unknown[]) => path === "/api/of/v2/users/7"
      ? new Promise((res) => { land = () => res({ id: 7, notice: "hers" }); })
      : base(path, ...rest));
    const user = userEvent.setup();
    drawer();
    await screen.findByRole("button", { name: "Notes settings" });
    expect(notes().value).toBe("");
    await user.click(notes());
    await user.tab();
    land();
    await waitFor(() => expect(notes().value).toBe("hers"));
    await user.click(notes());
    await user.tab();
    expect(mutate).not.toHaveBeenCalled();
    expect(relayPut.mock.calls.filter(([p]) => String(p).includes("/note"))).toEqual([]);
  });

  it("with no stored template the Infloww default shows", async () => {
    template = undefined;
    drawer();
    await waitFor(() => expect(notes().value).toBe(DEFAULT_FAN_NOTE));
    expect(DEFAULT_FAN_NOTE).toBe("Age:\nJob:\nPreferences:\nHobbies:\nNationality:\nGender:\nGF:\nOthers:");
  });

  it("the gear opens Edit default notes; Done saves and the open card updates", async () => {
    const user = userEvent.setup();
    drawer();
    await waitFor(() => expect(notes().value).toBe("Age:\nJob:"));
    await user.click(screen.getByRole("button", { name: "Notes settings" }));
    const dialog = await screen.findByRole("dialog", { name: "Edit default notes" });
    expect(box(dialog).value).toBe("Age:\nJob:");
    await user.clear(box(dialog));
    await user.type(box(dialog), "GF:");
    await user.click(within(dialog).getByRole("button", { name: "Done" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Edit default notes" })).toBeNull());
    await waitFor(() => expect(notes().value).toBe("GF:"));
    expect(mutate).not.toHaveBeenCalled();
  });

  it("switching to another fan closes the modal", async () => {
    const user = userEvent.setup();
    const view = drawer();
    await user.click(await screen.findByRole("button", { name: "Notes settings" }));
    await screen.findByRole("dialog", { name: "Edit default notes" });
    view.rerender(<FanDrawer open onClose={vi.fn()} accountId={ACCT} fanId={8} chat={CHAT} />);
    expect(screen.queryByRole("dialog", { name: "Edit default notes" })).toBeNull();
  });

  it("a chatter session has no gear", async () => {
    session.chatter = { id: "c1" };
    drawer();
    await waitFor(() => expect(notes().value).toBe("Age:\nJob:"));
    expect(screen.queryByRole("button", { name: "Notes settings" })).toBeNull();
    expect(screen.getByRole("button", { name: "Lists settings" })).toBeTruthy();
  });
});
