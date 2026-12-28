import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { cleanup, fireEvent, screen, within } from "@testing-library/react";

import { renderWithProviders } from "@/test-utils";

vi.mock("@/lib/relay", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/relay")>()),
  relay: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() },
}));

import AddCreatorModal from "@/components/setup/AddCreatorModal";
import { LINKERS, type SectionKey } from "@/components/setup/addCreatorMeta";
import { platformRow, type Platform } from "@/lib/platform";
import { relay, RelayError } from "@/lib/relay";

beforeEach(() => {
  (relay.get as unknown as Mock).mockReset().mockResolvedValue({});
});
afterEach(cleanup);

describe("AddCreatorModal submit target", () => {
  it.each<[Platform, SectionKey, string]>([
    ["onlyfans", "paste", "extension-login-form"],
    ["fansly", "fansly", "fansly-session-form"],
    ["privacy", "privacy", "privacy-session-form"],
  ])("%s extension sign-in: the footer submit targets the row's extensionFormId", (key, at, formId) => {
    renderWithProviders(<AddCreatorModal extInstalled={null} at={at} onClose={() => {}} />);
    const footer = screen.getByRole("dialog").lastElementChild as HTMLElement;
    const submits = [...footer.querySelectorAll('button[type="submit"]')];
    expect(submits.map((b) => b.getAttribute("form"))).toEqual([formId]);
    expect(platformRow(key)?.extensionFormId).toBe(formId);
    expect(document.getElementById(formId)?.tagName).toBe("FORM");
  });
});

describe("AddCreatorModal Fanvue", () => {
  const FV = "00000000-0000-4000-8000-000000000001";
  const consentOnly = (dialog: HTMLElement) => {
    expect(within(dialog).getByRole("button", { name: "Connect with Fanvue" })).toBeInTheDocument();
    expect(within(dialog).queryByRole("radiogroup", { name: "Login method" })).toBeNull();
    const section = dialog.querySelector("#add-creator-fanvue") as HTMLElement;
    expect(section.hidden).toBe(false);
    expect(section.querySelector('input[type="password"]')).toBeNull();
    expect(section.textContent).not.toMatch(/Browser login|extension/i);
  };

  it("a new creator who picks Fanvue sees the consent card as the only method", () => {
    renderWithProviders(<AddCreatorModal extInstalled={null} onClose={() => {}} />);
    const dialog = screen.getByRole("dialog");
    fireEvent.change(within(dialog).getAllByRole("textbox")[0], { target: { value: "Bella" } });
    fireEvent.change(within(dialog).getByRole("combobox"), { target: { value: "Female" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Next" }));
    fireEvent.click(within(dialog).getByRole("radio", { name: "Fanvue" }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Next" }));
    consentOnly(dialog);
  });

  it("a Fanvue Relink opens the same card, pinned to the creator", () => {
    expect(LINKERS.fanvue.pinsAccount).toBe(true);
    (relay.post as unknown as Mock).mockReset().mockReturnValue(new Promise(() => {}));
    vi.spyOn(window, "open").mockReturnValue({ location: { href: "" }, opener: null, close: vi.fn() } as unknown as Window);
    renderWithProviders(<AddCreatorModal extInstalled={null} at="fanvue" accountId={FV} onClose={() => {}} />);
    const dialog = screen.getByRole("dialog");
    consentOnly(dialog);
    fireEvent.click(within(dialog).getByRole("button", { name: "Connect with Fanvue" }));
    expect(relay.post).toHaveBeenCalledWith("/admin/fanvue/link/start", { expected_account_id: FV }, { cellAccountId: FV }, expect.any(AbortSignal));
  });

  it("Start over drops the consent return, so Back then Next shows an idle card", async () => {
    (relay.get as unknown as Mock).mockImplementation((path: string) =>
      path.startsWith("/admin/fanvue/link/") ? new Promise(() => {}) : Promise.resolve({}));
    renderWithProviders(
      <AddCreatorModal
        extInstalled={null} onClose={() => {}} fanvueResume={{ linkId: "L1" }}
        linkContext={{ fresh: true, details: { name: "Bella", gender: "Female" } }}
      />,
    );
    const dialog = screen.getByRole("dialog");
    fireEvent.click(await within(dialog).findByRole("button", { name: "Start over" }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Back" }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Next" }));
    expect(within(dialog).getByRole("button", { name: "Connect with Fanvue" })).toBeEnabled();
    expect(within(dialog).queryByRole("button", { name: "Start over" })).toBeNull();
    expect(within(dialog).queryByText(/Approve on Fanvue/)).toBeNull();
  });

  it("a failed retry after a failed return, then Back and Next, shows an idle card, never the old link", async () => {
    const get = (relay.get as unknown as Mock).mockImplementation((path: string) =>
      path.startsWith("/admin/fanvue/link/") ? Promise.reject(new RelayError(404, { detail: "gone" })) : Promise.resolve({}));
    (relay.post as unknown as Mock).mockReset().mockRejectedValue(new RelayError(500, { detail: "boom" }, "start_broke"));
    vi.spyOn(window, "open").mockReturnValue({ location: { href: "" }, opener: null, closed: false, close: vi.fn() } as unknown as Window);
    renderWithProviders(
      <AddCreatorModal
        extInstalled={null} onClose={() => {}} fanvueResume={{ linkId: "L1" }}
        linkContext={{ fresh: true, details: { name: "Bella", gender: "Female" } }}
      />,
    );
    const dialog = screen.getByRole("dialog");
    expect(await within(dialog).findByText("The Fanvue link expired. Try again.", undefined, { timeout: 3000 })).toBeInTheDocument();
    const oldPolls = get.mock.calls.filter(([p]) => p === "/admin/fanvue/link/L1").length;
    fireEvent.click(within(dialog).getByRole("button", { name: "Connect with Fanvue" }));
    expect(await within(dialog).findByText("Fanvue link failed (boom).")).toBeInTheDocument();
    fireEvent.click(await within(dialog).findByRole("button", { name: "Back" }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Next" }));
    expect(within(dialog).getByRole("button", { name: "Connect with Fanvue" })).toBeEnabled();
    expect(within(dialog).queryByRole("alert")).toBeNull();
    expect(within(dialog).queryByText(/Approve on Fanvue/)).toBeNull();
    await new Promise((r) => setTimeout(r, 1700));
    expect(get.mock.calls.filter(([p]) => p === "/admin/fanvue/link/L1")).toHaveLength(oldPolls);
    vi.restoreAllMocks();
  });
});

describe("AddCreatorModal privacy.com.br sign-ins", () => {
  it.each<[SectionKey, string, string]>([
    ["privacy", "add-creator-privacy", "privacy.com.br paste session"],
    ["privacyBrowser", "add-creator-privacy-browser", "privacy.com.br browser login"],
  ])("%s opens its own section and keeps the other method hidden", (at, id, name) => {
    renderWithProviders(<AddCreatorModal extInstalled={null} at={at} onClose={() => {}} />);
    const shown = document.getElementById(id)!;
    expect(shown).toHaveAttribute("aria-label", name);
    expect(shown).not.toHaveAttribute("hidden");
    const other = document.getElementById(at === "privacy" ? "add-creator-privacy-browser" : "add-creator-privacy");
    expect(other).toHaveAttribute("hidden");
  });

  it("the browser login asks for email or CPF as plain text", () => {
    const { container } = renderWithProviders(<AddCreatorModal extInstalled={null} at="privacyBrowser" onClose={() => {}} />);
    const id = container.ownerDocument.querySelector<HTMLInputElement>("#bb-privacy-email")!;
    expect(id.type).toBe("text");
    expect(container.ownerDocument.querySelector('label[for="bb-privacy-email"]')).toHaveTextContent(/email or CPF/i);
  });
});

describe("AddCreatorModal LoyalFans", () => {
  const LF = "LfMadeUpUid_0123456789-abcdefghijklmnopqrstuv";
  const shown = (dialog: HTMLElement) => {
    const section = dialog.querySelector("#add-creator-loyalfans") as HTMLElement;
    expect(section.hidden).toBe(false);
    expect(within(dialog).queryByRole("radiogroup", { name: "Login method" })).toBeNull();
    expect(section.textContent).not.toMatch(/extension|paste/i);
    return section;
  };

  it("a new creator who picks LoyalFans gets the browser login as the only method", () => {
    renderWithProviders(<AddCreatorModal extInstalled={null} onClose={() => {}} />);
    const dialog = screen.getByRole("dialog");
    fireEvent.change(within(dialog).getAllByRole("textbox")[0], { target: { value: "Lena" } });
    fireEvent.change(within(dialog).getByRole("combobox"), { target: { value: "Female" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Next" }));
    fireEvent.click(within(dialog).getByRole("radio", { name: "LoyalFans" }));
    expect(dialog.textContent).not.toMatch(/paste session/i);
    fireEvent.click(within(dialog).getByRole("button", { name: "Next" }));
    const id = shown(dialog).querySelector<HTMLInputElement>("#bb-loyalfans-email")!;
    expect(id.type).toBe("text");
    expect(dialog.querySelector('label[for="bb-loyalfans-email"]')).toHaveTextContent(/username or email/i);
  });

  it("a Relink pins the login to the creator it was opened for", async () => {
    const post = (relay.post as unknown as Mock).mockReset().mockReturnValue(new Promise(() => {}));
    renderWithProviders(<AddCreatorModal extInstalled={null} at="loyalfans" accountId={LF} onClose={() => {}} />);
    const dialog = screen.getByRole("dialog");
    const section = shown(dialog);
    fireEvent.change(section.querySelector("#bb-loyalfans-email")!, { target: { value: "lena" } });
    fireEvent.change(section.querySelector('input[type="password"]')!, { target: { value: "made-up" } });
    fireEvent.submit(section.querySelector("form")!);
    await vi.waitFor(() => expect(post).toHaveBeenCalledWith(
      "/admin/login/remote/start", expect.objectContaining({ platform: "loyalfans", expected_account_id: LF }), expect.anything()));
  });
});
