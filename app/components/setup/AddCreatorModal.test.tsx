import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { cleanup, screen } from "@testing-library/react";

import { renderWithProviders } from "@/test-utils";

vi.mock("@/lib/relay", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/relay")>()),
  relay: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() },
}));

import AddCreatorModal, { type SectionKey } from "@/components/setup/AddCreatorModal";
import { platformRow, type Platform } from "@/lib/platform";
import { relay } from "@/lib/relay";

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
