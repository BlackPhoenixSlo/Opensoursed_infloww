import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, render, screen, renderHook, waitFor } from "@testing-library/react";

const post = vi.fn();
vi.mock("@/lib/relay", () => ({ relay: { post: (...a: unknown[]) => post(...a) } }));

import { FAILED_RETRY_MS, resetTranslationsForTests, useTranslations } from "./useTranslations";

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
});
