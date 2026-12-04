import { afterEach, describe, expect, it } from "vitest";
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { readHideOriginal, readTranslateMode, readTranslateTarget } from "@/hooks/useTranslateMode";
import { APPLIED_SETTINGS_KEY } from "@/lib/appliedSettings";
import { sendTranslatedKey } from "@/lib/fanLanguage";
import { ANON_PRINCIPAL } from "@/lib/principalKey";
import { makeTestQueryClient, renderWithProviders } from "@/test-utils";
import { HeaderTranslate } from "./HeaderTranslate";

afterEach(() => {
  cleanup();
  localStorage.clear();
  window.dispatchEvent(new Event("storage"));
});

describe("HeaderTranslate", () => {
  it("the icon toggles the stored reading mode and reads pressed while on", async () => {
    const user = userEvent.setup();
    render(<HeaderTranslate />);
    const toggle = screen.getByRole("button", { name: "Translate messages" });
    expect(toggle).toHaveAttribute("aria-pressed", "false");
    await user.click(toggle);
    expect(readTranslateMode()).toBe(true);
    expect(localStorage.getItem("chatterly:translate-en")).toBe("1");
    expect(toggle).toHaveAttribute("aria-pressed", "true");
    expect(toggle).toHaveClass("bg-white");
    await user.click(toggle);
    expect(readTranslateMode()).toBe(false);
  });

  it("the chevron opens the settings: the target language (English by default) and Hide original text", async () => {
    const user = userEvent.setup();
    render(<HeaderTranslate />);
    const chevron = screen.getByRole("button", { name: "Translation settings" });
    await user.click(chevron);
    expect(chevron).toHaveAttribute("aria-expanded", "true");
    const pop = within(screen.getByRole("region", { name: "Translation settings" }));
    const language = pop.getByRole("combobox", { name: "Translate messages from fans into" });
    expect(language).toHaveDisplayValue("English");
    await user.selectOptions(language, "es");
    expect(readTranslateTarget()).toBe("es");
    expect(screen.getByRole("button", { name: "Translate messages" })).toHaveAttribute("title", "Translate fan messages into Spanish");

    const hide = pop.getByRole("switch", { name: /Hide original text/ });
    expect(hide).toHaveAttribute("aria-checked", "false");
    await user.click(hide);
    expect(hide).toHaveAttribute("aria-checked", "true");
    expect(readHideOriginal()).toBe(true);
    expect(readTranslateMode()).toBe(false);

    await user.click(document.body);
    expect(screen.queryByRole("region", { name: "Translation settings" })).toBeNull();
  });

  it("an unknown stored target falls back to English", () => {
    localStorage.setItem("chatterly:translate-target", "xx");
    expect(readTranslateTarget()).toBe("en");
  });

  it.each([
    [true, true],
    [false, false],
    [undefined, false],
  ])("translate_on_send=%s shows the Auto-translate on send switch: %s", async (onSend, shown) => {
    const user = userEvent.setup();
    const qc = makeTestQueryClient();
    qc.setQueryDefaults([...APPLIED_SETTINGS_KEY, ANON_PRINCIPAL, "acc1"], { initialData: { messaging: { ai_translation: true, translate_on_send: onSend } } });
    renderWithProviders(<HeaderTranslate accountId="acc1" />, qc);
    await user.click(screen.getByRole("button", { name: "Translation settings" }));
    const pop = within(screen.getByRole("region", { name: "Translation settings" }));
    const send = pop.queryByRole("switch", { name: /Auto-translate on send/ });
    if (!shown) {
      expect(send).toBeNull();
      return;
    }
    expect(send).toHaveAttribute("aria-checked", "true");
    await user.click(send!);
    expect(send).toHaveAttribute("aria-checked", "false");
    expect(localStorage.getItem(sendTranslatedKey(ANON_PRINCIPAL, "acc1"))).toBe("0");
  });
});
