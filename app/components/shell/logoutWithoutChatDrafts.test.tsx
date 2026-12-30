import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

import { ChatterProvider, useChatter } from "@/contexts/ChatterContext";
import { UserProvider, useUser } from "@/contexts/UserContext";
import { writeAuthSnapshot } from "@/lib/authSnapshot";
import { resetInline } from "@/lib/inlineBoot";
import { clearPersistedCache } from "@/lib/rqPersister";
import { forgetPush } from "@/lib/webPush";

vi.mock("@/lib/rqPersister", () => ({ clearPersistedCache: vi.fn(async () => {}) }));
vi.mock("@/lib/webPush", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/webPush")>()),
  forgetPush: vi.fn(async () => {}),
}));

const ALICE = { user_id: "u1", username: "alice" };
const CAROL = { chatter_id: "c1", username: "carol", display_name: null, color: null, owners: [] };
const DRAFT_KEY = "mp:draft:372011184:319285373";
const DRAFT_VAL = JSON.stringify({ who: "u:u1", at: 1, text: "typed fan reply" });

function jsonRes(body: unknown, status = 200): Response {
  return { ok: status < 400, status, json: () => Promise.resolve(body) } as unknown as Response;
}

let replace: ReturnType<typeof vi.fn>;
const realLocation = window.location;

beforeEach(() => {
  window.sessionStorage.clear();
  window.localStorage.clear();
  writeAuthSnapshot(null);
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url === "/auth/me") return jsonRes(ALICE);
    if (url === "/auth/logout") return jsonRes({ ok: true });
    if (url === "/chatter/me") return jsonRes(CAROL);
    if (url === "/chatter/logout") return jsonRes({ ok: true });
    return jsonRes([]);
  }));
  replace = vi.fn();
  Object.defineProperty(window, "location", { configurable: true, value: { ...realLocation, replace } });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  resetInline();
  window.sessionStorage.clear();
  window.localStorage.clear();
  Object.defineProperty(window, "location", { configurable: true, value: realLocation });
});

describe("logout without importing chatDrafts", () => {
  it("UserProvider logout wipes mp:draft:* from sessionStorage even when chatDrafts never loaded", async () => {
    window.sessionStorage.setItem(DRAFT_KEY, DRAFT_VAL);
    function LogoutBtn() {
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
        <UserProvider><LogoutBtn /></UserProvider>
      </QueryClientProvider>,
    );
    expect(await screen.findByText("alice")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Log out" }));
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/"));
    expect(window.sessionStorage.getItem(DRAFT_KEY)).toBeNull();
  });

  it("ChatterProvider logout wipes mp:draft:* from sessionStorage even when chatDrafts never loaded", async () => {
    window.sessionStorage.setItem(DRAFT_KEY, DRAFT_VAL);
    function LogoutBtn() {
      const { chatter, logout } = useChatter();
      return (
        <div>
          <span>{chatter?.username ?? "none"}</span>
          <button type="button" onClick={() => void logout()}>Log out</button>
        </div>
      );
    }
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <ChatterProvider><LogoutBtn /></ChatterProvider>
      </QueryClientProvider>,
    );
    expect(await screen.findByText("carol")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Log out" }));
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/"));
    expect(window.sessionStorage.getItem(DRAFT_KEY)).toBeNull();
  });
});
