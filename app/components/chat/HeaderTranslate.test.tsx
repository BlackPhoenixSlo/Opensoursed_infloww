import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, renderHook, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { wipeIdentityStorage } from "@/contexts/UserContext";
import { readTranslateMode, useHideOriginal, useTranslateTarget } from "@/hooks/useTranslateMode";
import { APPLIED_SETTINGS_KEY } from "@/lib/appliedSettings";
import { relay } from "@/lib/relay";
import { sendTranslatedKey } from "@/lib/fanLanguage";
import { ANON_PRINCIPAL } from "@/lib/principalKey";
import { makeTestQueryClient, renderWithProviders } from "@/test-utils";
import { HeaderTranslate, SendRepliesSwitch } from "./HeaderTranslate";

const { identity } = vi.hoisted(() => ({ identity: { principal: "anon" } }));
vi.mock("@/hooks/useEmployeeKey", async (original) => ({
  ...await original<typeof import("@/hooks/useEmployeeKey")>(),
  usePrincipalId: () => identity.principal,
}));

afterEach(() => {
  identity.principal = ANON_PRINCIPAL;
  cleanup();
  localStorage.clear();
  window.dispatchEvent(new Event("storage"));
});

describe("HeaderTranslate", () => {
  it("the icon toggles the stored reading mode and reads pressed while on", async () => {
    const user = userEvent.setup();
    const qc = makeTestQueryClient();
    qc.setQueryData([...APPLIED_SETTINGS_KEY, ANON_PRINCIPAL, null], { messaging: { ai_translation: true } });
    renderWithProviders(<HeaderTranslate accountId={null} />, qc);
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

  it("keeps the stored preference intact while the Creator policy locks translation", async () => {
    localStorage.setItem("chatterly:translate-en", "1");
    const qc = makeTestQueryClient();
    qc.setQueryData([...APPLIED_SETTINGS_KEY, ANON_PRINCIPAL, "acc1"], { messaging: { ai_translation: false } });
    renderWithProviders(<HeaderTranslate accountId="acc1" />, qc);
    const toggle = screen.getByRole("button", { name: "Translate messages" });
    expect(toggle).toBeDisabled();
    expect(toggle).toHaveAttribute("aria-pressed", "false");
    expect(toggle).toHaveAttribute("title", "Translation is off for this Creator");
    await userEvent.click(toggle);
    expect(readTranslateMode()).toBe(true);
  });

  it("points to the per-message Translate only while the Creator's auto-translate alone is off", () => {
    const qc = makeTestQueryClient();
    qc.setQueryData([...APPLIED_SETTINGS_KEY, ANON_PRINCIPAL, "acc1"], { messaging: { ai_translation: false, manual_only: true } });
    renderWithProviders(<HeaderTranslate accountId="acc1" />, qc);
    const toggle = screen.getByRole("button", { name: "Translate messages" });
    expect(toggle).toBeDisabled();
    expect(toggle).toHaveAttribute("title", "Auto-translate is off for this Creator");
  });

  it("does not carry the per-message hint over to the next Creator while its settings are unresolved", () => {
    const get = vi.spyOn(relay, "get").mockImplementation(() => new Promise(() => {}));
    try {
      const qc = makeTestQueryClient();
      qc.setQueryData([...APPLIED_SETTINGS_KEY, ANON_PRINCIPAL, "acc1"], { messaging: { ai_translation: false, manual_only: true } });
      const { rerender } = renderWithProviders(<HeaderTranslate accountId="acc1" />, qc);
      rerender(<HeaderTranslate accountId="acc2" />);
      expect(screen.getByRole("button", { name: "Translate messages" })).toHaveAttribute("title", "Translation is off for this Creator");
    } finally {
      get.mockRestore();
    }
  });

  it("the chevron opens the settings: the target language (English by default) and Hide original text", async () => {
    const user = userEvent.setup();
    const qc = makeTestQueryClient();
    qc.setQueryData([...APPLIED_SETTINGS_KEY, ANON_PRINCIPAL, null], { messaging: { ai_translation: true } });
    renderWithProviders(<HeaderTranslate accountId={null} />, qc);
    const chevron = screen.getByRole("button", { name: "Translation settings" });
    await user.click(chevron);
    expect(chevron).toHaveAttribute("aria-expanded", "true");
    const pop = within(screen.getByRole("region", { name: "Translation settings" }));
    const language = pop.getByRole("combobox", { name: "Translate messages from fans into" });
    expect(language).toHaveDisplayValue("English");
    await user.selectOptions(language, "es");
    expect(localStorage.getItem(`mp:translate-target:${ANON_PRINCIPAL}`)).toBe("es");
    expect(screen.getByRole("button", { name: "Translate messages" })).toHaveAttribute("title", "Translate fan messages into Spanish");

    const hide = pop.getByRole("switch", { name: /Hide original text/ });
    expect(hide).toHaveAttribute("aria-checked", "false");
    await user.click(hide);
    expect(hide).toHaveAttribute("aria-checked", "true");
    expect(localStorage.getItem(`mp:translate-hide-original:${ANON_PRINCIPAL}`)).toBe("1");
    expect(readTranslateMode()).toBe(false);

    await user.click(document.body);
    expect(screen.queryByRole("region", { name: "Translation settings" })).toBeNull();
  });

  it("an unknown stored target falls back to English", () => {
    localStorage.setItem(`mp:translate-target:${ANON_PRINCIPAL}`, "xx");
    expect(renderHook(useTranslateTarget).result.current[0]).toBe("en");
  });

  it("keeps both reading preferences through a sign-out and back in", async () => {
    identity.principal = "alice";
    const { result, rerender } = renderHook(() => [useTranslateTarget(), useHideOriginal()] as const);
    act(() => {
      result.current[0][1]("fr");
      result.current[1][1](true);
    });
    await act(() => wipeIdentityStorage());
    identity.principal = ANON_PRINCIPAL;
    rerender();
    identity.principal = "alice";
    rerender();
    expect([result.current[0][0], result.current[1][0]]).toEqual(["fr", true]);
  });

  it("isolates both reading preferences across principals", () => {
    localStorage.setItem("chatterly:translate-target", "es");
    localStorage.setItem("chatterly:translate-hide-original", "1");
    localStorage.setItem("mp:translate-target:alice", "de");
    localStorage.setItem("mp:translate-hide-original:alice", "1");
    identity.principal = "alice";
    const { result, rerender } = renderHook(() => [useTranslateTarget()[0], useHideOriginal()[0]]);
    expect(result.current).toEqual(["de", true]);
    identity.principal = "bob";
    rerender();
    expect(result.current).toEqual(["en", false]);
    identity.principal = "alice";
    rerender();
    expect(result.current).toEqual(["de", true]);
  });

  it("loads the current Creator's applied setting when the cache is empty", async () => {
    const get = vi.spyOn(relay, "get").mockResolvedValue({ messaging: { translate_on_send: true } });
    try {
      renderWithProviders(<SendRepliesSwitch accountId="acc1" />);
      expect(await screen.findByRole("switch", { name: /Auto-translate on send/ })).toBeVisible();
      expect(get).toHaveBeenCalledExactlyOnceWith("/admin/settings/applied", { accountId: "acc1" });
    } finally {
      get.mockRestore();
    }
  });

  it("hides the switch while the next Creator's settings are unresolved", async () => {
    const get = vi.spyOn(relay, "get").mockImplementation(() => new Promise(() => {}));
    try {
      const qc = makeTestQueryClient();
      qc.setQueryData([...APPLIED_SETTINGS_KEY, ANON_PRINCIPAL, "acc1"],
        { messaging: { ai_translation: true, translate_on_send: true } });
      const { rerender } = renderWithProviders(<HeaderTranslate accountId="acc1" />, qc);
      await userEvent.click(screen.getByRole("button", { name: "Translation settings" }));
      expect(screen.getByRole("switch", { name: /Auto-translate on send/ })).toBeVisible();
      rerender(<HeaderTranslate accountId="acc2" />);
      expect(screen.queryByRole("switch", { name: /Auto-translate on send/ })).toBeNull();
    } finally {
      get.mockRestore();
    }
  });

  it("opening public translation settings does not refetch stale applied settings", async () => {
    const get = vi.spyOn(relay, "get").mockResolvedValue({ messaging: { ai_translation: true } });
    try {
      const qc = makeTestQueryClient();
      const queryKey = [...APPLIED_SETTINGS_KEY, ANON_PRINCIPAL, "acc1"];
      qc.setQueryData(queryKey, { messaging: { ai_translation: true } });
      renderWithProviders(<HeaderTranslate accountId="acc1" />, qc);
      await qc.invalidateQueries({ queryKey, refetchType: "none" });
      await userEvent.click(screen.getByRole("button", { name: "Translation settings" }));
      expect(screen.queryByRole("switch", { name: /Auto-translate on send/ })).toBeNull();
      expect(get).not.toHaveBeenCalled();
    } finally {
      get.mockRestore();
    }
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
