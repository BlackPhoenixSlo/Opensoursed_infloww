import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

import { UserProvider, useUser, wipeIdentityStorage } from "@/contexts/UserContext";
import { REVALIDATE_COOLDOWN_MS } from "@/contexts/userSessionReducer";
import { cookieValue, rememberScope } from "@/lib/screenEntry";
import { clearPersistedCache } from "@/lib/rqPersister";
import { forgetPush } from "@/lib/webPush";
import { resetInline, seedInline, takeInline } from "@/lib/inlineBoot";
import { prefetchScreen, resetScreenBundles, screenBundleKeys } from "@/lib/screenBundle";
import { AUTH_SNAPSHOT_KEY, readAuthSnapshotRecord, writeAuthSnapshot } from "@/lib/authSnapshot";
import { chatDraftKey, flushChatDrafts, readChatDraft, writeChatDraft } from "@/lib/chatDrafts";
import { massDraftKey, tickMassList } from "@/lib/ofMirrorMass";
import { setPerfIdentity, ssePrincipal } from "@/lib/perfIdentity";

vi.mock("@/lib/rqPersister", () => ({ clearPersistedCache: vi.fn(async () => {}) }));
vi.mock("@/lib/webPush", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/webPush")>()),
  forgetPush: vi.fn(async () => {}),
}));

type Body = { user_id?: string; username?: string } | null;
function jsonRes(body: Body, ok = true, status = ok ? 200 : 500) {
  return { ok, status, json: () => Promise.resolve(body) } as unknown as Response;
}

function Probe() {
  const { user, loading, boot, banner, retry, clearUserLocally } = useUser();
  return (
    <div>
      <span data-testid="loading">{loading ? "loading" : "ready"}</span>
      <span data-testid="user">{user ? user.username : "none"}</span>
      <span data-testid="boot">{boot}</span>
      <span data-testid="banner">{banner ?? "no-banner"}</span>
      <button onClick={retry}>Retry</button>
      <button onClick={clearUserLocally}>Clear</button>
    </div>
  );
}

function renderProvider() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <UserProvider>
        <Probe />
      </UserProvider>
    </QueryClientProvider>,
  );
}

function setVisibility(state: "visible" | "hidden") {
  Object.defineProperty(document, "visibilityState", { configurable: true, value: state });
}

const ALICE = { user_id: "u1", username: "alice" };
const BOB = { user_id: "u2", username: "bob" };

let fetchMock: ReturnType<typeof vi.fn>;
let nowOffset = 0;
const realDateNow = Date.now.bind(Date);
function advanceNow(ms = REVALIDATE_COOLDOWN_MS + 1) {
  nowOffset += ms;
}

beforeEach(() => {
  nowOffset = 0;
  vi.spyOn(Date, "now").mockImplementation(() => realDateNow() + nowOffset);
  fetchMock = vi.fn();
  writeAuthSnapshot(null);
  setVisibility("visible");
  vi.stubGlobal("fetch", fetchMock);
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  resetInline();
});

describe("UserContext focus/visibility revalidation", () => {
  it("re-fetches /auth/me on window focus after cooldown and adopts the fresh user", async () => {
    fetchMock.mockResolvedValueOnce(jsonRes(ALICE)).mockResolvedValue(jsonRes(BOB));
    renderProvider();

    expect(await screen.findByText("alice")).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(1);

    act(() => { window.dispatchEvent(new Event("focus")); });
    expect(fetchMock).toHaveBeenCalledTimes(1);

    advanceNow();
    act(() => { window.dispatchEvent(new Event("focus")); });

    expect(await screen.findByText("bob")).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(screen.getByTestId("loading")).toHaveTextContent("ready");
  });

  it("skips rapid focus and visibility switches inside cooldown, but revalidates at once on cross-tab auth snapshot change", async () => {
    fetchMock.mockResolvedValueOnce(jsonRes(ALICE)).mockResolvedValue(jsonRes(BOB));
    renderProvider();
    expect(await screen.findByText("alice")).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(1);

    for (let i = 0; i < 5; i++) {
      advanceNow(1_000);
      act(() => {
        window.dispatchEvent(new Event("focus"));
        document.dispatchEvent(new Event("visibilitychange"));
      });
    }
    expect(fetchMock).toHaveBeenCalledTimes(1);

    act(() => {
      window.dispatchEvent(new StorageEvent("storage", { key: AUTH_SNAPSHOT_KEY }));
    });
    expect(await screen.findByText("bob")).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("revalidates on visibilitychange while VISIBLE, but never while HIDDEN", async () => {
    fetchMock.mockResolvedValueOnce(jsonRes(ALICE)).mockResolvedValue(jsonRes(BOB));
    renderProvider();
    expect(await screen.findByText("alice")).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(1);

    advanceNow();
    setVisibility("hidden");
    act(() => {
      document.dispatchEvent(new Event("visibilitychange"));
      window.dispatchEvent(new Event("focus"));
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(screen.getByTestId("user")).toHaveTextContent("alice");

    setVisibility("visible");
    act(() => { document.dispatchEvent(new Event("visibilitychange")); });
    expect(await screen.findByText("bob")).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("does not double-fire while a revalidation is already in flight", async () => {
    let releaseFocus!: () => void;
    const pending = new Promise<Response>((resolve) => {
      releaseFocus = () => resolve(jsonRes(BOB));
    });
    fetchMock.mockResolvedValueOnce(jsonRes(ALICE)).mockReturnValueOnce(pending);
    renderProvider();
    expect(await screen.findByText("alice")).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(1);

    advanceNow();
    act(() => {
      window.dispatchEvent(new Event("focus"));
      window.dispatchEvent(new Event("focus"));
    });
    expect(fetchMock).toHaveBeenCalledTimes(2);

    await act(async () => { releaseFocus(); await pending; });
    expect(await screen.findByText("bob")).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});

describe("UserContext logout", () => {
  it("waits for the persisted cache delete to commit before navigating away", async () => {
    let commit!: () => void;
    const realLocation = window.location;
    const replace = vi.fn();
    Object.defineProperty(window, "location", { configurable: true, value: { ...realLocation, replace } });
    try {
      fetchMock.mockResolvedValue(jsonRes(ALICE));
      let done = false;
      function LogoutProbe() {
        const { logout } = useUser();
        return <button onClick={() => void logout().then(() => { done = true; })}>Log out</button>;
      }
      render(
        <QueryClientProvider client={new QueryClient()}>
          <UserProvider><LogoutProbe /></UserProvider>
        </QueryClientProvider>,
      );

      await vi.waitFor(() => expect(fetchMock).toHaveBeenCalled());
      await act(async () => { await Promise.resolve(); });
      vi.mocked(clearPersistedCache).mockClear().mockReturnValueOnce(new Promise<void>((r) => { commit = r; }));

      act(() => { screen.getByRole("button", { name: "Log out" }).click(); });
      await vi.waitFor(() => expect(clearPersistedCache).toHaveBeenCalled());
      await act(async () => { await Promise.resolve(); });
      expect(replace).not.toHaveBeenCalled();

      await act(async () => { commit(); });
      await vi.waitFor(() => expect(done).toBe(true));
      expect(replace).toHaveBeenCalledWith("/");
    } finally {
      Object.defineProperty(window, "location", { configurable: true, value: realLocation });
    }
  });
});

describe("UserContext logout and push", () => {
  it("waits for the push drain (forgetPush) before the logout request leaves", async () => {
    const realLocation = window.location;
    Object.defineProperty(window, "location", { configurable: true, value: { ...realLocation, replace: vi.fn() } });
    try {
      fetchMock.mockResolvedValue(jsonRes(ALICE));
      function LogoutProbe() {
        const { logout } = useUser();
        return <button onClick={() => void logout()}>Log out</button>;
      }
      render(
        <QueryClientProvider client={new QueryClient()}>
          <UserProvider><LogoutProbe /></UserProvider>
        </QueryClientProvider>,
      );
      await vi.waitFor(() => expect(fetchMock).toHaveBeenCalled());
      let drained!: () => void;
      vi.mocked(forgetPush).mockImplementationOnce(() => new Promise<void>((r) => { drained = r; }));
      const loggedOut = () => fetchMock.mock.calls.some(([u]) => u === "/auth/logout");

      act(() => { screen.getByRole("button", { name: "Log out" }).click(); });
      await act(async () => { await new Promise((r) => setTimeout(r, 20)); });
      expect(forgetPush).toHaveBeenCalled();
      expect(loggedOut()).toBe(false);

      await act(async () => { drained(); });
      await vi.waitFor(() => expect(loggedOut()).toBe(true));
    } finally {
      Object.defineProperty(window, "location", { configurable: true, value: realLocation });
    }
  });
});

describe("wipeIdentityStorage", () => {
  it("expires the saved scope's cookie with the saved scope (the next principal's Messages Pro load guesses afresh)", async () => {
    window.localStorage.setItem("chatterly:scope", "model:m1");
    rememberScope(true);
    expect(cookieValue(document.cookie, "chatterly_scope")).toBe("model");
    await wipeIdentityStorage();
    expect(window.localStorage.getItem("chatterly:scope")).toBeNull();
    expect(cookieValue(document.cookie, "chatterly_scope")).toBeUndefined();
  });
});

describe("UserContext boot against an unreachable relay", () => {
  it.each<[string, () => Promise<Response>]>([
    ["the fetch throws", () => Promise.reject(new TypeError("Failed to fetch"))],
    ["the proxy answers 500 (relay down behind the Next rewrite)", () => Promise.resolve(jsonRes(null, false, 500))],
  ])("%s: the retry state, not signed out; Retry signs in once it answers", async (_name, down) => {
    fetchMock.mockImplementationOnce(down).mockResolvedValue(jsonRes(ALICE));
    renderProvider();
    expect(await screen.findByText("unreachable")).toBeInTheDocument();
    expect(screen.getByTestId("user")).toHaveTextContent("none");
    expect(screen.getByTestId("loading")).toHaveTextContent("ready");

    act(() => { screen.getByRole("button", { name: "Retry" }).click(); });
    expect(await screen.findByText("alice")).toBeInTheDocument();
    expect(screen.getByTestId("boot")).toHaveTextContent("settled");
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("a 502 at boot over a snapshot (relay mid-restart) keeps the painted user and re-probes on its own", async () => {
    writeAuthSnapshot(ALICE);
    try {
      fetchMock.mockResolvedValueOnce(jsonRes(null, false, 502)).mockResolvedValue(jsonRes(ALICE));
      renderProvider();
      expect(await screen.findByText("unreachable")).toBeInTheDocument();
      expect(screen.getByTestId("user")).toHaveTextContent("alice");
      expect(await screen.findByText("settled", {}, { timeout: 4_000 })).toBeInTheDocument();
      expect(screen.getByTestId("user")).toHaveTextContent("alice");
      expect(fetchMock.mock.calls.map((c) => String(c[0]))).toEqual(["/auth/me", "/auth/me"]);
    } finally {
      writeAuthSnapshot(null);
    }
  });

  it("a same-tab snapshot wipe is rewritten on the next same-user answer", async () => {
    const key = "chatterly:auth-snapshot:v1";
    fetchMock.mockResolvedValue(jsonRes(ALICE));
    renderProvider();
    expect(await screen.findByText("alice")).toBeInTheDocument();
    await vi.waitFor(() => expect(window.localStorage.getItem(key)).not.toBeNull());
    window.localStorage.removeItem(key);
    advanceNow();
    act(() => { window.dispatchEvent(new Event("focus")); });
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    await vi.waitFor(() => expect(window.localStorage.getItem(key)).not.toBeNull());
  });

  it("a focus on the retry state probes nothing: only Retry re-runs the boot", async () => {
    fetchMock.mockRejectedValueOnce(new TypeError("Failed to fetch")).mockResolvedValue(jsonRes(ALICE));
    renderProvider();
    expect(await screen.findByText("unreachable")).toBeInTheDocument();
    act(() => {
      window.dispatchEvent(new Event("focus"));
      document.dispatchEvent(new Event("visibilitychange"));
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(screen.getByTestId("boot")).toHaveTextContent("unreachable");
  });

  it("a hung boot probe times out into the retry state", async () => {
    const timeout = new AbortController();
    const spy = vi.spyOn(AbortSignal, "timeout").mockReturnValue(timeout.signal);
    try {
      fetchMock.mockImplementation((_url: string, init: RequestInit) => new Promise((_resolve, reject) => {
        init.signal?.addEventListener("abort", () => reject(init.signal?.reason));
      }));
      renderProvider();
      await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
      expect(screen.getByTestId("boot")).toHaveTextContent("probing");
      expect(spy).toHaveBeenCalledWith(expect.any(Number));
      act(() => { timeout.abort(new DOMException("timed out", "TimeoutError")); });
      expect(await screen.findByText("unreachable")).toBeInTheDocument();
    } finally {
      spy.mockRestore();
    }
  });

  it("a 401 at boot is the sign-in form, not the retry state", async () => {
    fetchMock.mockResolvedValue(jsonRes(null, false, 401));
    renderProvider();
    expect(await screen.findByText("ready")).toBeInTheDocument();
    expect(screen.getByTestId("boot")).toHaveTextContent("settled");
    expect(screen.getByTestId("user")).toHaveTextContent("none");
  });

  it("a network error on a focus revalidation keeps the user", async () => {
    fetchMock.mockResolvedValueOnce(jsonRes(ALICE)).mockRejectedValue(new TypeError("Failed to fetch"));
    renderProvider();
    expect(await screen.findByText("alice")).toBeInTheDocument();
    advanceNow();
    act(() => { window.dispatchEvent(new Event("focus")); });
    expect(fetchMock).toHaveBeenCalledTimes(2);
    await vi.waitFor(() => {
      act(() => { window.dispatchEvent(new Event("focus")); });
      expect(fetchMock).toHaveBeenCalledTimes(3);
    });
    expect(screen.getByTestId("user")).toHaveTextContent("alice");
    expect(screen.getByTestId("boot")).toHaveTextContent("settled");
  });

  it("a focus revalidation adopting another user drops the unused inline answers and screen bundles (next agency read goes to network)", async () => {
    localStorage.clear();
    resetScreenBundles();
    seedInline({ "/admin/settings/applied": Promise.resolve({ status: 200, body: "{}" }) });
    await prefetchScreen(
      { kind: "chat", accountId: "150", fanId: "600", lacks: ["savedReplies", "sensitiveWords", "settings"] },
      async () => ({ answers: [] }),
    );
    expect(screenBundleKeys()).toHaveLength(1);
    fetchMock.mockResolvedValueOnce(jsonRes(ALICE)).mockResolvedValue(jsonRes(BOB));
    renderProvider();
    expect(await screen.findByText("alice")).toBeInTheDocument();
    advanceNow();
    act(() => { window.dispatchEvent(new Event("focus")); });
    expect(await screen.findByText("bob")).toBeInTheDocument();
    expect(takeInline("/admin/settings/applied")).toBeNull();
    expect(screenBundleKeys()).toEqual([]);
  });

  it("a boot answered by the inline /auth/me keeps the agency seed; a boot that falls back to the network drops it", async () => {
    localStorage.clear();
    seedInline({
      "/auth/me": Promise.resolve({ status: 200, body: JSON.stringify(ALICE) }),
      "/admin/settings/applied": Promise.resolve({ status: 200, body: "{}" }),
    });
    renderProvider();
    expect(await screen.findByText("alice")).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
    expect(takeInline("/admin/settings/applied")).not.toBeNull();
  });

  it("a same-user focus revalidation keeps unused inline answers", async () => {
    localStorage.clear();
    seedInline({
      "/auth/me": Promise.resolve({ status: 200, body: JSON.stringify(ALICE) }),
      "/admin/settings/applied": Promise.resolve({ status: 200, body: "{}" }),
    });
    fetchMock.mockResolvedValue(jsonRes(ALICE));
    renderProvider();
    expect(await screen.findByText("alice")).toBeInTheDocument();
    act(() => { window.dispatchEvent(new StorageEvent("storage", { key: AUTH_SNAPSHOT_KEY })); });
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    await act(async () => { await Promise.resolve(); });
    expect(takeInline("/admin/settings/applied")).not.toBeNull();
  });

  it("a boot whose /auth/me comes from the network drops unused inline answers", async () => {
    localStorage.clear();
    seedInline({ "/admin/settings/applied": Promise.resolve({ status: 200, body: "{}" }) });
    fetchMock.mockResolvedValue(jsonRes(BOB));
    renderProvider();
    expect(await screen.findByText("bob")).toBeInTheDocument();
    expect(takeInline("/admin/settings/applied")).toBeNull();
  });

  it("a revalidate answer landing after a local sign-out is dropped", async () => {
    let release!: () => void;
    const pending = new Promise<Response>((resolve) => { release = () => resolve(jsonRes(ALICE)); });
    fetchMock.mockResolvedValueOnce(jsonRes(ALICE)).mockReturnValueOnce(pending).mockResolvedValue(jsonRes(null));
    renderProvider();
    expect(await screen.findByText("alice")).toBeInTheDocument();
    advanceNow();
    act(() => { window.dispatchEvent(new Event("focus")); });
    expect(fetchMock).toHaveBeenCalledTimes(2);

    act(() => { screen.getByRole("button", { name: "Clear" }).click(); });
    expect(screen.getByTestId("user")).toHaveTextContent("none");
    await act(async () => { release(); await new Promise((r) => setTimeout(r, 0)); });
    expect(screen.getByTestId("user")).toHaveTextContent("none");
    advanceNow();
    act(() => { window.dispatchEvent(new Event("focus")); });
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });

  it("the boot effect re-running mid-revalidation neither drops the answer nor blocks the next focus", async () => {
    let release!: () => void;
    const pending = new Promise<Response>((resolve) => { release = () => resolve(jsonRes(BOB)); });
    fetchMock.mockResolvedValueOnce(jsonRes(ALICE)).mockReturnValueOnce(pending).mockResolvedValue(jsonRes(BOB));
    const tree = (qc: QueryClient) => (
      <QueryClientProvider client={qc}><UserProvider><Probe /></UserProvider></QueryClientProvider>
    );
    const { rerender } = render(tree(new QueryClient()));
    expect(await screen.findByText("alice")).toBeInTheDocument();
    advanceNow();
    act(() => { window.dispatchEvent(new Event("focus")); });
    expect(fetchMock).toHaveBeenCalledTimes(2);

    rerender(tree(new QueryClient()));
    await act(async () => { release(); await pending; });
    expect(await screen.findByText("bob")).toBeInTheDocument();
    advanceNow();
    act(() => { window.dispatchEvent(new Event("focus")); });
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });
});

describe("UserContext boot behind a blocking proxy or a silent relay", () => {
  beforeEach(() => { localStorage.clear(); });

  it("a 403 at boot is the blocked banner at once; Retry re-probes and signs in once it answers", async () => {
    fetchMock.mockResolvedValueOnce(jsonRes(null, false, 403)).mockResolvedValue(jsonRes(ALICE));
    renderProvider();
    expect(await screen.findByText("blocked")).toBeInTheDocument();
    expect(screen.getByTestId("user")).toHaveTextContent("none");
    act(() => { screen.getByRole("button", { name: "Retry" }).click(); });
    expect(await screen.findByText("alice")).toBeInTheDocument();
    expect(screen.getByTestId("banner")).toHaveTextContent("no-banner");
    expect(screen.getByTestId("boot")).toHaveTextContent("settled");
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it.each<[string, () => Response | Error, string, string]>([
    ["200 with the user: signed in", () => jsonRes(ALICE), "alice", "no-banner"],
    ["401: signed out, plain form", () => jsonRes(null, false, 401), "none", "no-banner"],
    ["the fetch throws (the 15 s abort): the banner stays", () => new DOMException("timed out", "TimeoutError"),
      "none", "slow"],
  ])("no answer after ME_SLOW_MS: the slow banner, the probe keeps running; late %s", async (_n, late, user, banner) => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    try {
      let settle!: () => void;
      fetchMock.mockReturnValueOnce(new Promise<Response>((resolve, reject) => {
        settle = () => { const r = late(); if (r instanceof Error) reject(r); else resolve(r); };
      }));
      renderProvider();
      expect(fetchMock).toHaveBeenCalledTimes(1);
      act(() => { vi.advanceTimersByTime(2_999); });
      expect(screen.getByTestId("banner")).toHaveTextContent("no-banner");
      act(() => { vi.advanceTimersByTime(1); });
      expect(screen.getByTestId("banner")).toHaveTextContent("slow");
      expect(screen.getByTestId("boot")).toHaveTextContent("probing");
      expect(fetchMock).toHaveBeenCalledTimes(1);
      await act(async () => { settle(); await Promise.resolve(); await Promise.resolve(); });
      expect(screen.getByTestId("user")).toHaveTextContent(user);
      expect(screen.getByTestId("banner")).toHaveTextContent(banner);
    } finally {
      vi.useRealTimers();
    }
  });

  it("an answer before ME_SLOW_MS clears the slow timer: no banner later", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    try {
      fetchMock.mockResolvedValue(jsonRes(null, false, 401));
      renderProvider();
      await act(async () => { await Promise.resolve(); await Promise.resolve(); });
      act(() => { vi.advanceTimersByTime(10_000); });
      expect(screen.getByTestId("banner")).toHaveTextContent("no-banner");
      expect(screen.getByTestId("boot")).toHaveTextContent("settled");
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("UserContext NH4 cross-tab identity and SSE principal guards", () => {
  it("withholds ssePrincipal during snapshot boot until /auth/me settles", async () => {
    writeAuthSnapshot(ALICE);
    let release!: () => void;
    const pending = new Promise<Response>((resolve) => { release = () => resolve(jsonRes(ALICE)); });
    fetchMock.mockReturnValueOnce(pending);
    renderProvider();

    expect(await screen.findByText("alice")).toBeInTheDocument();
    expect(ssePrincipal()).toBeNull();

    await act(async () => { release(); await pending; });
    expect(ssePrincipal()).toBe("u:u1");
  });

  it("drops an in-flight /auth/me probe when cross-tab storage logout arrives and re-fetches immediately", async () => {
    let releaseStale!: () => void;
    const staleProbe = new Promise<Response>((resolve) => { releaseStale = () => resolve(jsonRes(ALICE)); });
    fetchMock
      .mockResolvedValueOnce(jsonRes(ALICE))
      .mockReturnValueOnce(staleProbe)
      .mockResolvedValueOnce(jsonRes(null, false, 401));
    renderProvider();
    expect(await screen.findByText("alice")).toBeInTheDocument();

    advanceNow();
    act(() => { window.dispatchEvent(new Event("focus")); });
    expect(fetchMock).toHaveBeenCalledTimes(2);

    act(() => {
      window.dispatchEvent(new StorageEvent("storage", { key: AUTH_SNAPSHOT_KEY, newValue: null }));
    });
    expect(fetchMock).toHaveBeenCalledTimes(3);
    expect(await screen.findByText("none")).toBeInTheDocument();

    await act(async () => { releaseStale(); await staleProbe; });
    expect(screen.getByTestId("user")).toHaveTextContent("none");
  });

  it("wipes tab-local React Query cache and drafts on cross-tab user switch while preserving the new user snapshot", async () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    fetchMock.mockResolvedValueOnce(jsonRes(ALICE)).mockResolvedValueOnce(jsonRes(BOB));
    render(
      <QueryClientProvider client={qc}>
        <UserProvider><Probe /></UserProvider>
      </QueryClientProvider>,
    );
    expect(await screen.findByText("alice")).toBeInTheDocument();
    qc.setQueryData(["messages", "a1", 99], [{ id: 1, text: "alice-secret" }]);
    writeChatDraft("a1", 99, "alice draft");
    writeAuthSnapshot(BOB);

    act(() => {
      window.dispatchEvent(new StorageEvent("storage", { key: AUTH_SNAPSHOT_KEY }));
    });
    expect(await screen.findByText("bob")).toBeInTheDocument();
    expect(qc.getQueryData(["messages", "a1", 99])).toBeUndefined();
    expect(readChatDraft("a1", 99)).toBe("");
    expect(readAuthSnapshotRecord()?.user.user_id).toBe("u2");
  });

  it("logout from chat clears loaded RAM mirrors (chatDrafts) and sessionStorage drafts, while same-user refresh and Creator switch keep them", async () => {
    const realLocation = window.location;
    const replace = vi.fn();
    Object.defineProperty(window, "location", { configurable: true, value: { ...realLocation, replace } });
    try {
      window.sessionStorage.clear();
      setPerfIdentity("user", "u1", null, true);
      fetchMock.mockImplementation(async (url: string) =>
        url === "/auth/logout" ? jsonRes(null, true, 200) : jsonRes(ALICE),
      );
      function ChatLogoutProbe() {
        const { user, logout } = useUser();
        return (
          <div>
            <span>{user?.username ?? "none"}</span>
            <button type="button" onClick={() => void logout()}>Log out</button>
          </div>
        );
      }
      render(
        <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
          <UserProvider><ChatLogoutProbe /></UserProvider>
        </QueryClientProvider>,
      );
      expect(await screen.findByText("alice")).toBeInTheDocument();

      writeChatDraft("100", 7, "creator 100 draft");
      writeChatDraft("200", 8, "creator 200 draft");
      flushChatDrafts();
      tickMassList(window.sessionStorage, "100", "fans");

      advanceNow();
      act(() => { window.dispatchEvent(new Event("focus")); });
      await vi.waitFor(() => expect(fetchMock.mock.calls.filter(([u]) => u === "/auth/me")).toHaveLength(2));
      expect(readChatDraft("100", 7)).toBe("creator 100 draft");
      expect(readChatDraft("200", 8)).toBe("creator 200 draft");
      expect(window.sessionStorage.getItem(massDraftKey("100"))).not.toBeNull();

      act(() => { screen.getByRole("button", { name: "Log out" }).click(); });
      await vi.waitFor(() => expect(replace).toHaveBeenCalledWith("/"));
      flushChatDrafts();
      expect(readChatDraft("100", 7)).toBe("");
      expect(readChatDraft("200", 8)).toBe("");
      expect(window.sessionStorage.getItem(chatDraftKey("100", 7))).toBeNull();
      expect(window.sessionStorage.getItem(massDraftKey("100"))).toBeNull();
    } finally {
      setPerfIdentity("user", null, null, false);
      window.sessionStorage.clear();
      Object.defineProperty(window, "location", { configurable: true, value: realLocation });
    }
  });
});
