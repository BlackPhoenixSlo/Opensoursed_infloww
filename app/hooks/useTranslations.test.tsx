import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, render, screen, renderHook, waitFor } from "@testing-library/react";

const post = vi.fn();
vi.mock("@/lib/relay", () => ({ relay: { post: (...a: unknown[]) => post(...a) } }));

import { runIdentityResets } from "@/lib/identityReset";
import {
  FAILED_RETRY_MS, MAX_TRANSLATIONS_PER_SCOPE, MAX_TRANSLATION_SCOPES, resetTranslationsForTests,
  translationScopeCountForTests, useTranslations,
} from "./useTranslations";

beforeEach(() => {
  resetTranslationsForTests();
  post.mockReset();
});
afterEach(() => vi.useRealTimers());

describe("useTranslations", () => {
  it("sends the Fan's language as the hint and keeps its answers apart from unhinted ones", async () => {
    post.mockImplementation((_p: string, body: { texts: string[]; hint?: string }) =>
      Promise.resolve({ results: body.texts.map(() => ({ text: body.hint ? "Yes" : "And", lang: body.hint ?? "et" })) }));

    const hinted = renderHook(() => useTranslations(["Ja"], true, "acct-1", "de", null, "en"));
    await waitFor(() => expect(hinted.result.current.get("Ja")?.text).toBe("Yes"));
    expect(post).toHaveBeenCalledWith("/admin/translate", { texts: ["Ja"], target: "en", hint: "de" }, { accountId: "acct-1" });

    const plain = renderHook(() => useTranslations(["Ja"], true, "acct-1", null, null, "en"));
    await waitFor(() => expect(plain.result.current.get("Ja")?.text).toBe("And"));
    expect(post).toHaveBeenLastCalledWith("/admin/translate", { texts: ["Ja"], target: "en" }, { accountId: "acct-1" });
  });

  it("keeps unhinted translations scoped to the fan", async () => {
    post.mockResolvedValueOnce({ results: [{ text: "Yes", lang: "de" }] })
      .mockResolvedValueOnce({ results: [{ text: "I", lang: "pl" }] });
    const { result, rerender } = renderHook(({ fan }) => useTranslations(["Ja"], true, "acct-1", null, fan, "en"), {
      initialProps: { fan: "fan-1" },
    });
    await waitFor(() => expect(result.current.get("Ja")?.text).toBe("Yes"));
    rerender({ fan: "fan-2" });
    await waitFor(() => expect(result.current.get("Ja")?.text).toBe("I"));
    expect(post).toHaveBeenCalledTimes(2);
  });

  it("renders a request that finishes after switching away and back", async () => {
    let finish = () => {};
    post.mockImplementationOnce(() => new Promise((resolve) => {
      finish = () => resolve({ results: [{ text: "Hello", lang: "de" }] });
    })).mockResolvedValueOnce({ results: [{ text: "Bonjour", lang: "de" }] });
    const texts = ["Hallo"];
    function Translation({ target }: { target: string }) {
      const cache = useTranslations(texts, true, "acct-1", null, null, target);
      return <output>{cache.get("Hallo")?.text ?? "Pending"}</output>;
    }
    const { rerender } = render(<Translation target="en" />);
    rerender(<Translation target="fr" />);
    await screen.findByText("Bonjour");
    rerender(<Translation target="en" />);
    expect(screen.getByText("Pending")).toBeVisible();
    await act(async () => finish());
    expect(screen.getByText("Hello")).toBeVisible();
    expect(post).toHaveBeenCalledTimes(2);
  });

  it("keeps waiting for a slow answer instead of marking it failed", async () => {
    vi.useFakeTimers();
    post.mockImplementationOnce(() => new Promise((resolve) => {
      setTimeout(resolve, 30_000, { results: [{ text: "Hello", lang: "de" }] });
    }));
    const texts = ["Hallo"];
    function Translation() {
      const cache = useTranslations(texts, true, "acct-1", null, null, "en");
      return <output>{cache.has("Hallo") ? cache.get("Hallo")?.text ?? "Failed" : "Pending"}</output>;
    }
    render(<Translation />);
    await act(async () => vi.advanceTimersByTimeAsync(29_000));
    expect(screen.getByText("Pending")).toBeVisible();
    await act(async () => vi.advanceTimersByTimeAsync(1_000));
    expect(screen.getByText("Hello")).toBeVisible();
    expect(post).toHaveBeenCalledTimes(1);
  });

  it("asks again for a failed text once FAILED_RETRY_MS has passed, not before", async () => {
    const now = vi.spyOn(Date, "now").mockReturnValue(1_000_000);
    post.mockResolvedValueOnce({ results: [null] });
    const { result, rerender } = renderHook(({ texts }) => useTranslations(texts, true, "acct-1", null, null, "en"), {
      initialProps: { texts: ["hallo"] },
    });
    await waitFor(() => expect(result.current.get("hallo")).toBeNull());
    expect(post).toHaveBeenCalledTimes(1);

    rerender({ texts: ["hallo"].slice() });
    expect(post).toHaveBeenCalledTimes(1);

    now.mockReturnValue(1_000_000 + FAILED_RETRY_MS);
    post.mockResolvedValueOnce({ results: [{ text: "hello", lang: "de" }] });
    rerender({ texts: ["hallo"].slice() });
    await waitFor(() => expect(result.current.get("hallo")?.text).toBe("hello"));
    expect(post).toHaveBeenCalledTimes(2);
    now.mockRestore();
  });

  it("a refused auto read or another Creator's refusal never backs off a manual click", async () => {
    post.mockImplementation((_p: string, body: { texts: string[]; manual?: boolean }, opts: { accountId: string }) =>
      Promise.resolve({ results: body.texts.map((t) => (body.manual && opts.accountId === "acct-1" ? { text: `EN ${t}`, lang: "es" } : null)) }));
    const auto = renderHook(() => useTranslations(["hola"], true, "acct-1", null, "fan-1", "en"));
    await waitFor(() => expect(auto.result.current.get("hola")).toBeNull());
    const other = renderHook(() => useTranslations(["hola"], true, "acct-2", "es", null, "en", true));
    await waitFor(() => expect(other.result.current.get("hola")).toBeNull());

    const click = renderHook(() => useTranslations(["hola"], true, "acct-1", null, "fan-1", "en", true));
    await waitFor(() => expect(click.result.current.get("hola")?.text).toBe("EN hola"));
    const hinted = renderHook(() => useTranslations(["hola"], true, "acct-1", "es", null, "en", true));
    await waitFor(() => expect(hinted.result.current.get("hola")?.text).toBe("EN hola"));
    expect(post).toHaveBeenCalledTimes(4);
    expect(post).toHaveBeenLastCalledWith("/admin/translate", { texts: ["hola"], target: "en", hint: "es", manual: true }, { accountId: "acct-1" });
  });

  describe("long-shift caps", () => {
    const echo = (_p: string, body: { texts: string[] }) =>
      Promise.resolve({ results: body.texts.map((t) => ({ text: `en:${t}`, lang: "de" })) });

    it("keeps at most MAX_TRANSLATION_SCOPES fan scopes, never evicting a mounted one", async () => {
      post.mockImplementation(echo);
      const open = renderHook(() => useTranslations(["Hallo"], true, "acct-1", null, "fan-open", "en"));
      await waitFor(() => expect(open.result.current.get("Hallo")?.text).toBe("en:Hallo"));
      for (let i = 0; i < 70; i++) {
        const fan = renderHook(() => useTranslations([`t${i}`], true, "acct-1", null, `fan-${i}`, "en"));
        await waitFor(() => expect(fan.result.current.get(`t${i}`)?.text).toBe(`en:t${i}`));
        fan.unmount();
        expect(translationScopeCountForTests()).toBeLessThanOrEqual(MAX_TRANSLATION_SCOPES);
      }
      const calls = post.mock.calls.length;
      open.rerender();
      expect(open.result.current.get("Hallo")?.text).toBe("en:Hallo");
      expect(post).toHaveBeenCalledTimes(calls);
    });

    it("trims one scope to MAX_TRANSLATIONS_PER_SCOPE, keeping the newest", async () => {
      post.mockImplementation(echo);
      let cache: Map<string, unknown> = new Map();
      for (let batch = 0; batch < 10; batch++) {
        const texts = Array.from({ length: 25 }, (_, i) => `b${batch}-${i}`);
        const hook = renderHook(() => useTranslations(texts, true, "acct-1", "de", null, "en"));
        await waitFor(() => expect(texts.every((t) => hook.result.current.has(t))).toBe(true));
        cache = hook.result.current;
        hook.unmount();
      }
      expect(cache.size).toBe(MAX_TRANSLATIONS_PER_SCOPE);
      expect(cache.has("b9-24")).toBe(true);
      expect(cache.has("b0-0")).toBe(false);
    });

    it("never evicts texts a mounted thread still shows, so a long thread does not refetch in a loop", async () => {
      post.mockImplementation(echo);
      const texts = Array.from({ length: 250 }, (_, i) => `m${i}`);
      const { result } = renderHook(() => useTranslations(texts, true, "acct-1", "de", null, "en"));
      await waitFor(() => expect(texts.every((t) => result.current.has(t))).toBe(true));
      const calls = post.mock.calls.length;
      await act(async () => { await new Promise((r) => setTimeout(r, 20)); });
      expect(post).toHaveBeenCalledTimes(calls);
      expect(calls).toBe(Math.ceil(250 / 40));
    });

    it("forgets every translated text on logout", async () => {
      post.mockImplementation(echo);
      const hook = renderHook(() => useTranslations(["Hallo"], true, "acct-1", null, "fan-1", "en"));
      await waitFor(() => expect(hook.result.current.get("Hallo")?.text).toBe("en:Hallo"));
      hook.unmount();
      expect(translationScopeCountForTests()).toBe(1);
      runIdentityResets();
      expect(translationScopeCountForTests()).toBe(0);
    });
  });
});
