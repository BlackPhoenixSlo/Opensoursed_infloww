import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

import { UserProvider, useUser } from "@/contexts/UserContext";
import { REVALIDATE_COOLDOWN_MS } from "@/contexts/userSessionReducer";
import { useInsightsBlocks } from "@/components/chat/useInsightsBlocks";
import { readScriptCursorFor, useScriptCursor } from "@/hooks/useScriptCursor";
import { useFanLanguage, useSendTranslated } from "@/lib/fanLanguage";
import { resolveShareToken } from "@/lib/shareToken";
import { dropStoredCaches } from "@/lib/storageSync";

vi.mock("@/lib/rqPersister", () => ({ clearPersistedCache: vi.fn(async () => {}) }));
vi.mock("@/lib/webPush", async (orig) => ({
  ...(await orig<typeof import("@/lib/webPush")>()),
  forgetPush: vi.fn(async () => {}),
}));
vi.mock("@/hooks/useEmployeeKey", () => ({
  usePrincipalId: () => "u-1",
  useEmployeeKey: () => "u-1",
}));

beforeEach(() => {
  window.localStorage.clear();
  dropStoredCaches();
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  window.history.replaceState({}, "", "/");
  window.localStorage.clear();
  dropStoredCaches();
});

describe("NLW sync storage read/write count guards", () => {
  it("resolveShareToken reads localStorage once across 200 calls and updates on URL/storage changes", () => {
    const getSpy = vi.spyOn(Storage.prototype, "getItem");
    for (let i = 0; i < 200; i++) expect(resolveShareToken()).toBeNull();
    expect(getSpy).toHaveBeenCalledTimes(1);

    window.localStorage.setItem("chatterly:share_token", "tok-1");
    window.dispatchEvent(new StorageEvent("storage", { key: "chatterly:share_token", newValue: "tok-1" }));
    expect(resolveShareToken()).toBe("tok-1");
    expect(resolveShareToken()).toBe("tok-1");
    expect(getSpy).toHaveBeenCalledTimes(2);

    window.history.replaceState({}, "", "/?t=tok-url");
    expect(resolveShareToken()).toBe("tok-url");
    expect(resolveShareToken()).toBe("tok-url");
    expect(getSpy).toHaveBeenCalledTimes(2);
  });

  it("mounted chat hooks do 0 localStorage reads across 30 re-renders and submit cursor reads, while staying synced across tabs", () => {
    function Harness({ tick }: { tick: number }) {
      const [lang] = useFanLanguage("acc-1", 42);
      const [sendTr] = useSendTranslated("acc-1");
      const { shown } = useInsightsBlocks(null);
      const [cursor] = useScriptCursor("acc-1", 42);
      return <div data-testid="state">{`${tick}:${lang ?? "-"}:${sendTr ? 1 : 0}:${shown.length}:${cursor?.step ?? -1}`}</div>;
    }

    const getSpy = vi.spyOn(Storage.prototype, "getItem");
    const view = render(<Harness tick={0} />);
    getSpy.mockClear();

    for (let i = 1; i <= 30; i++) {
      view.rerender(<Harness tick={i} />);
      expect(readScriptCursorFor("acc-1", 42)).toBeNull();
    }
    expect(getSpy).toHaveBeenCalledTimes(0);

    window.localStorage.setItem("mp:fan-lang:acc-1:42", "es");
    act(() => {
      window.dispatchEvent(new StorageEvent("storage", { key: "mp:fan-lang:acc-1:42", newValue: "es" }));
    });
    expect(screen.getByTestId("state").textContent).toContain(":es:");
  });

  it("UserProvider focus/visibility revalidation with unchanged user does 0 auth-snapshot writes", async () => {
    let now = 1_000_000;
    vi.spyOn(Date, "now").mockImplementation(() => now);
    const user = { user_id: "u1", username: "alice" };
    const fetchMock = vi.fn(async () => ({ ok: true, status: 200, json: async () => user }) as unknown as Response);
    vi.stubGlobal("fetch", fetchMock);
    Object.defineProperty(document, "visibilityState", { configurable: true, value: "visible" });

    function Probe() {
      const { user: u } = useUser();
      return <span>{u?.username ?? "none"}</span>;
    }

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <UserProvider><Probe /></UserProvider>
      </QueryClientProvider>,
    );
    expect(await screen.findByText("alice")).toBeInTheDocument();

    const setSpy = vi.spyOn(Storage.prototype, "setItem");
    now += REVALIDATE_COOLDOWN_MS + 1;
    act(() => { window.dispatchEvent(new Event("focus")); });
    await act(async () => { await Promise.resolve(); await Promise.resolve(); });
    now += REVALIDATE_COOLDOWN_MS + 1;
    act(() => { document.dispatchEvent(new Event("visibilitychange")); });
    await act(async () => { await Promise.resolve(); await Promise.resolve(); });

    expect(fetchMock).toHaveBeenCalledTimes(3);
    const snapWrites = setSpy.mock.calls.filter(([k]) => k === "chatterly:auth-snapshot:v1").length;
    expect(snapWrites).toBe(0);
  });
});
