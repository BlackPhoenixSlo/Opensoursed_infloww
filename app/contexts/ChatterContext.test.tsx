import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

import { ChatterProvider, useChatter } from "@/contexts/ChatterContext";
import { broadcastAuthChange } from "@/lib/authSnapshot";
import { chatDraftKey, flushChatDrafts, readChatDraft, writeChatDraft } from "@/lib/chatDrafts";
import { setPerfIdentity, ssePrincipal } from "@/lib/perfIdentity";
import { forgetPush } from "@/lib/webPush";

vi.mock("@/lib/webPush", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/webPush")>()),
  forgetPush: vi.fn(async () => {}),
}));

function Probe() {
  const { chatter, loading, unreachable, reprobe } = useChatter();
  return (
    <div>
      <span data-testid="state">{loading ? "loading" : chatter ? chatter.username : "none"}</span>
      <span data-testid="unreachable">{unreachable ? "yes" : "no"}</span>
      <button onClick={reprobe}>Reprobe</button>
    </div>
  );
}

const CAROL = { chatter_id: "c1", username: "carol", display_name: null, color: null, owners: [] };
const res = (body: unknown, status = 200) =>
  ({ ok: status < 400, status, json: () => Promise.resolve(body) }) as unknown as Response;

let fetchMock: ReturnType<typeof vi.fn>;
beforeEach(() => {
  fetchMock = vi.fn();
  vi.stubGlobal("fetch", fetchMock);
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  sessionStorage.clear();
});

describe("ChatterContext reprobe", () => {
  it("drops the outage's cached null: loading until /chatter/me answers again", async () => {
    let release!: () => void;
    const answer = new Promise<Response>((resolve) => { release = () => resolve(res(CAROL)); });
    fetchMock.mockImplementation((url: string) => {
      if (url !== "/chatter/me") return Promise.resolve(res([]));
      return fetchMock.mock.calls.filter(([u]) => u === "/chatter/me").length === 1
        ? Promise.resolve(res(null, 502))
        : answer;
    });
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <ChatterProvider><Probe /></ChatterProvider>
      </QueryClientProvider>,
    );
    expect(await screen.findByText("none")).toBeInTheDocument();

    act(() => { screen.getByRole("button", { name: "Reprobe" }).click(); });
    expect(await screen.findByText("loading")).toBeInTheDocument();

    await act(async () => { release(); await answer; });
    expect(await screen.findByText("carol")).toBeInTheDocument();
  });
});

describe("ChatterContext over a relay restart", () => {
  it.each([502, 429, 403, 408, 404])("a %i on the refetch keeps the persisted chatter instead of caching null", async (status) => {
    fetchMock.mockImplementation((url: string) => Promise.resolve(url === "/chatter/me" ? res(null, status) : res([])));
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    qc.setQueryData(["chatter", "self"], CAROL, { updatedAt: 1 });
    render(
      <QueryClientProvider client={qc}>
        <ChatterProvider><Probe /></ChatterProvider>
      </QueryClientProvider>,
    );
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledWith("/chatter/me", expect.anything()));
    await vi.waitFor(() => expect(qc.getQueryState(["chatter", "self"])?.status).toBe("error"));
    expect(screen.getByTestId("state")).toHaveTextContent("carol");
    expect(screen.getByTestId("unreachable")).toHaveTextContent("no");
    expect(qc.getQueryData(["chatter", "self"])).toEqual(CAROL);
  });

  it("a 401 on the refetch clears the cached chatter (real auth loss)", async () => {
    fetchMock.mockImplementation((url: string) => Promise.resolve(url === "/chatter/me" ? res(null, 401) : res([])));
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    qc.setQueryData(["chatter", "self"], CAROL, { updatedAt: 1 });
    render(
      <QueryClientProvider client={qc}>
        <ChatterProvider><Probe /></ChatterProvider>
      </QueryClientProvider>,
    );
    await vi.waitFor(() => expect(screen.getByTestId("state")).toHaveTextContent("none"));
    expect(screen.getByTestId("unreachable")).toHaveTextContent("no");
    expect(qc.getQueryData(["chatter", "self"])).toBeNull();
  });

  it.each([502, 429, 403])("cold boot %i marks chatter unreachable instead of signed out", async (status) => {
    fetchMock.mockImplementation((url: string) => Promise.resolve(url === "/chatter/me" ? res(null, status) : res([])));
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <ChatterProvider><Probe /></ChatterProvider>
      </QueryClientProvider>,
    );
    expect(await screen.findByText("none")).toBeInTheDocument();
    expect(screen.getByTestId("unreachable")).toHaveTextContent("yes");
  });
});

describe("ChatterContext logout", () => {
  it("waits for the push drain (forgetPush) before the logout request leaves", async () => {
    const realLocation = window.location;
    Object.defineProperty(window, "location", { configurable: true, value: { ...realLocation, replace: vi.fn() } });
    try {
      fetchMock.mockImplementation((url: string) => Promise.resolve(res(url === "/chatter/me" ? CAROL : [])));
      function LogoutProbe() {
        const { logout } = useChatter();
        return <button onClick={() => void logout()}>Log out</button>;
      }
      render(
        <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
          <ChatterProvider><LogoutProbe /></ChatterProvider>
        </QueryClientProvider>,
      );
      await vi.waitFor(() => expect(fetchMock).toHaveBeenCalled());
      let drained!: () => void;
      vi.mocked(forgetPush).mockImplementationOnce(() => new Promise<void>((r) => { drained = r; }));
      const loggedOut = () => fetchMock.mock.calls.some(([u]) => u === "/chatter/logout");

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

  it("sign-out drops the chatter's drafts so the pagehide save cannot write them back", async () => {
    const realLocation = window.location;
    const replace = vi.fn();
    Object.defineProperty(window, "location", { configurable: true, value: { ...realLocation, replace } });
    try {
      fetchMock.mockImplementation((url: string) => Promise.resolve(res(url === "/chatter/me" ? CAROL : [])));
      function LogoutProbe() {
        const { logout } = useChatter();
        return <button onClick={() => void logout()}>Log out</button>;
      }
      render(
        <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
          <ChatterProvider><LogoutProbe /></ChatterProvider>
        </QueryClientProvider>,
      );
      setPerfIdentity("chatter", "c1");
      writeChatDraft("100", 7, "carol's half reply");
      act(() => { screen.getByRole("button", { name: "Log out" }).click(); });
      await vi.waitFor(() => expect(replace).toHaveBeenCalledWith("/"));
      flushChatDrafts();
      expect(readChatDraft("100", 7)).toBe("");
      expect(sessionStorage.getItem(chatDraftKey("100", 7))).toBeNull();
    } finally {
      setPerfIdentity("chatter", null);
      Object.defineProperty(window, "location", { configurable: true, value: realLocation });
    }
  });

  it("cross-tab auth broadcast suspends SSE principal, refetches /chatter/me, and clears old chatter drafts", async () => {
    const DANA = { chatter_id: "c2", username: "dana", display_name: null, color: null, owners: [] };
    let calls = 0;
    fetchMock.mockImplementation((url: string) => {
      if (url !== "/chatter/me") return Promise.resolve(res([]));
      calls += 1;
      return Promise.resolve(res(calls === 1 ? CAROL : DANA));
    });
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    qc.setQueryData(["chatter", "self", "accounts"], [{ account_id: "acc-carol", nickname: "CarolModel" }]);
    render(
      <QueryClientProvider client={qc}>
        <ChatterProvider><Probe /></ChatterProvider>
      </QueryClientProvider>,
    );
    expect(await screen.findByText("carol")).toBeInTheDocument();
    expect(ssePrincipal()).toBe("c:c1");
    writeChatDraft("100", 7, "carol secret");
    qc.setQueryData(["messages", "100", 7], [{ id: 1 }]);

    act(() => { broadcastAuthChange("other-tab"); });
    await vi.waitFor(() => expect(screen.getByTestId("state")).toHaveTextContent("dana"));
    expect(ssePrincipal()).toBe("c:c2");
    expect(readChatDraft("100", 7)).toBe("");
    expect(qc.getQueryData(["messages", "100", 7])).toBeUndefined();
    expect(qc.getQueryData(["chatter", "self", "accounts"])).not.toEqual([{ account_id: "acc-carol", nickname: "CarolModel" }]);
    setPerfIdentity("chatter", null);
  });

  it("withholds ssePrincipal on fresh hydrated persisted chatter until live /chatter/me answers and stays confirmed during background refetch", async () => {
    let releaseBoot!: () => void;
    let releaseBg!: () => void;
    let calls = 0;
    fetchMock.mockImplementation((url: string) => {
      if (url !== "/chatter/me") return Promise.resolve(res([]));
      calls += 1;
      if (calls === 1) return new Promise<Response>((r) => { releaseBoot = () => r(res(CAROL)); });
      return new Promise<Response>((r) => { releaseBg = () => r(res(CAROL)); });
    });
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    qc.setQueryData(["chatter", "self"], CAROL, { updatedAt: Date.now() - 1_000 });
    render(
      <QueryClientProvider client={qc}>
        <ChatterProvider><Probe /></ChatterProvider>
      </QueryClientProvider>,
    );
    expect(screen.getByTestId("state")).toHaveTextContent("carol");
    expect(ssePrincipal()).toBeNull();

    await act(async () => { releaseBoot(); await Promise.resolve(); });
    await vi.waitFor(() => expect(ssePrincipal()).toBe("c:c1"));

    act(() => { void qc.refetchQueries({ queryKey: ["chatter", "self"], exact: true }); });
    expect(ssePrincipal()).toBe("c:c1");
    await act(async () => { releaseBg(); await Promise.resolve(); });
    expect(ssePrincipal()).toBe("c:c1");
    setPerfIdentity("chatter", null);
  });
});
