import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

import ChatterLogin from "@/components/auth/ChatterLogin";
import SecurityPersonalTab from "@/components/settings/SecurityPersonalTab";
import { ChatterProvider, useChatter } from "@/contexts/ChatterContext";
import { clearIdentityMemory, UserProvider, useUser, wipeIdentityStorage } from "@/contexts/UserContext";
import { REVALIDATE_COOLDOWN_MS } from "@/contexts/userSessionReducer";
import { AUTH_SNAPSHOT_KEY, writeAuthSnapshot } from "@/lib/authSnapshot";
import { resetInline } from "@/lib/inlineBoot";
import { applyScript, chatDraftKey } from "@/lib/ofMirrorChat";
import { massDraftKey, tickMassList } from "@/lib/ofMirrorMass";
import { loadVaultPick, vaultPickKey } from "@/lib/ofMirrorPick";
import { draftKey, saveDraft } from "@/lib/ofMirrorPostDraft";
import { clearPersistedCache } from "@/lib/rqPersister";
import { forgetPush } from "@/lib/webPush";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(""),
}));
vi.mock("@/lib/rqPersister", () => ({ clearPersistedCache: vi.fn(async () => {}) }));
vi.mock("@/lib/webPush", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/webPush")>()),
  forgetPush: vi.fn(async () => {}),
}));

const ALICE = { user_id: "u1", username: "alice" };
const CAROL = { chatter_id: "c1", username: "carol", display_name: null, color: null, owners: [] };

const VAULT_PICK_KEY = vaultPickKey("100", "messages/chat/state-vault", "42");
const DRAFT_KEYS = [
  "mp:draft:100:7",
  massDraftKey("100"),
  chatDraftKey("100", "42"),
  draftKey("100"),
  draftKey("home:100"),
  VAULT_PICK_KEY,
] as const;

const KEEP_SESSION_KEYS: Record<string, string> = {
  "oi:post-composer-op:100": JSON.stringify({ key: "k1", id: "op1" }),
  "oi:of-post-op:100": JSON.stringify({ key: "k2", id: "op2" }),
  "oi:of-vault-story-op:100": JSON.stringify({ key: "k3", id: "op3" }),
  "oi:of-story-op:100": JSON.stringify({ key: "k4", id: "op4" }),
  "oi:vault-batch-op:100": JSON.stringify({ key: "k5", id: "op5" }),
  "oi:ofm:stats:v2": "1",
  "oi:ofm:stats:v3": "1",
  "other:keep": "keep-session",
};

const KEEP_LOCAL_KEYS: Record<string, string> = {
  "oi:ofm:insights": "0",
  "chatterly:theme": "dark",
  "other:keep": "keep-local",
};

function jsonRes(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function seedAllDrafts(includeLocal = false): void {
  window.sessionStorage.setItem("mp:draft:100:7", JSON.stringify({ who: "u:u1", at: 1, text: "private fan reply" }));
  tickMassList(window.sessionStorage, "100", "fans");
  applyScript(
    window.sessionStorage,
    "100",
    "42",
    { text: "private mirror chat", price: 0, lockedText: false, media: [], previews: [], taggedUsers: [] },
    null,
  );
  saveDraft(window.sessionStorage, "100", { text: "private new post", tagged_users: [], media_files: [], thumbs: [] });
  saveDraft(window.sessionStorage, "home:100", { text: "private home post", tagged_users: [], media_files: [], thumbs: [] });
  window.sessionStorage.setItem(VAULT_PICK_KEY, JSON.stringify({ ids: [61], thumbs: ["t.jpg"] }));

  if (includeLocal) {
    for (const k of DRAFT_KEYS) {
      window.localStorage.setItem(k, window.sessionStorage.getItem(k) ?? "seed");
    }
  }
  for (const [k, v] of Object.entries(KEEP_SESSION_KEYS)) window.sessionStorage.setItem(k, v);
  for (const [k, v] of Object.entries(KEEP_LOCAL_KEYS)) window.localStorage.setItem(k, v);
}

function expectDraftsGone(storage: Storage): void {
  expect(DRAFT_KEYS.filter((k) => storage.getItem(k) !== null)).toEqual([]);
}

function expectDraftsKept(storage: Storage): void {
  for (const k of DRAFT_KEYS) {
    expect(storage.getItem(k), k).not.toBeNull();
  }
  expect(loadVaultPick(storage, VAULT_PICK_KEY).ids).toEqual([61]);
}

function expectNonDraftsKept(): void {
  for (const [k, v] of Object.entries(KEEP_SESSION_KEYS)) {
    expect(window.sessionStorage.getItem(k), k).toBe(v);
  }
  for (const [k, v] of Object.entries(KEEP_LOCAL_KEYS)) {
    expect(window.localStorage.getItem(k), k).toBe(v);
  }
}

let fetchMock: ReturnType<typeof vi.fn>;
let replace: ReturnType<typeof vi.fn>;
const realLocation = window.location;
let nowOffset = 0;
const realDateNow = Date.now.bind(Date);

beforeEach(() => {
  nowOffset = 0;
  vi.spyOn(Date, "now").mockImplementation(() => realDateNow() + nowOffset);
  window.sessionStorage.clear();
  window.localStorage.clear();
  writeAuthSnapshot(null);
  fetchMock = vi.fn(async (url: string) => {
    if (url === "/auth/me") return jsonRes(ALICE);
    if (url === "/auth/logout") return jsonRes({ ok: true });
    if (url === "/chatter/me") return jsonRes(CAROL);
    if (url === "/chatter/logout") return jsonRes({ ok: true });
    return jsonRes([]);
  });
  vi.stubGlobal("fetch", fetchMock);
  replace = vi.fn();
  Object.defineProperty(window, "location", { configurable: true, value: { ...realLocation, replace } });
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  resetInline();
  window.sessionStorage.clear();
  window.localStorage.clear();
  Object.defineProperty(window, "location", { configurable: true, value: realLocation });
});

describe("identity draft sweep without loading chatDrafts", () => {
  it("wipeIdentityStorage sweeps all draft prefixes in localStorage and sessionStorage, preserving oi:*-op:* and oi:ofm:*", async () => {
    seedAllDrafts(true);
    await wipeIdentityStorage();
    expectDraftsGone(window.sessionStorage);
    expectDraftsGone(window.localStorage);
    expectNonDraftsKept();
  });

  it("clearIdentityMemory sweeps tab-local sessionStorage drafts without importing chatDrafts and keeps shared localStorage", () => {
    seedAllDrafts(false);
    writeAuthSnapshot({ user_id: "u2", username: "bob" });
    clearIdentityMemory();
    expectDraftsGone(window.sessionStorage);
    expect(window.localStorage.getItem(AUTH_SNAPSHOT_KEY)).not.toBeNull();
    expectNonDraftsKept();
  });

  it("logout from Settings (SecurityPersonalTab) wipes mp:draft: and OF Mirror drafts even when chat modules never loaded", async () => {
    seedAllDrafts(true);
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <UserProvider>
          <SecurityPersonalTab />
        </UserProvider>
      </QueryClientProvider>,
    );
    expect(await screen.findByText("You are signed in as alice.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/"));
    expectDraftsGone(window.sessionStorage);
    expectDraftsGone(window.localStorage);
    expectNonDraftsKept();
  });

  it("chatter logout from a page that never loaded chat code wipes all draft prefixes and preserves non-draft oi:* keys", async () => {
    seedAllDrafts(true);
    function ChatterLogoutBtn() {
      const { chatter, logout } = useChatter();
      return (
        <div>
          <span>{chatter?.username ?? "none"}</span>
          <button type="button" onClick={() => void logout()}>Log out</button>
        </div>
      );
    }
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <ChatterProvider>
          <ChatterLogoutBtn />
        </ChatterProvider>
      </QueryClientProvider>,
    );
    expect(await screen.findByText("carol")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Log out" }));
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/"));
    expectDraftsGone(window.sessionStorage);
    expectDraftsGone(window.localStorage);
    expectNonDraftsKept();
  });

  it("cross-tab logout wipes tab-local sessionStorage drafts on a page that never loaded chat code", async () => {
    seedAllDrafts(false);
    let authed = true;
    fetchMock.mockImplementation(async (url: string) => {
      if (url === "/auth/me") return authed ? jsonRes(ALICE) : jsonRes(null, 401);
      return jsonRes([]);
    });
    function Who() {
      const { user } = useUser();
      return <span data-testid="who">{user?.username ?? "none"}</span>;
    }
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <UserProvider><Who /></UserProvider>
      </QueryClientProvider>,
    );
    expect(await screen.findByText("alice")).toBeInTheDocument();

    authed = false;
    act(() => {
      window.dispatchEvent(new StorageEvent("storage", { key: AUTH_SNAPSHOT_KEY, newValue: null }));
    });
    expect(await screen.findByText("none")).toBeInTheDocument();
    expectDraftsGone(window.sessionStorage);
    expectNonDraftsKept();
  });

  it("drafts survive normal reload, same-user session refresh, Creator switch, and same-user cross-tab storage activity", async () => {
    seedAllDrafts(false);
    writeAuthSnapshot(ALICE);
    function Who() {
      const { user } = useUser();
      return <span data-testid="who">{user?.username ?? "none"}</span>;
    }
    const qc1 = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const first = render(
      <QueryClientProvider client={qc1}>
        <UserProvider><Who /></UserProvider>
      </QueryClientProvider>,
    );
    expect(await screen.findByText("alice")).toBeInTheDocument();

    nowOffset += REVALIDATE_COOLDOWN_MS + 1;
    act(() => { window.dispatchEvent(new Event("focus")); });
    await waitFor(() => expect(fetchMock.mock.calls.filter(([u]) => u === "/auth/me")).toHaveLength(2));
    expectDraftsKept(window.sessionStorage);

    window.localStorage.setItem("chatterly:scope", "model:200");
    act(() => {
      window.dispatchEvent(new StorageEvent("storage", { key: "chatterly:scope", newValue: "model:200" }));
      window.dispatchEvent(new StorageEvent("storage", { key: AUTH_SNAPSHOT_KEY }));
    });
    await waitFor(() => expect(fetchMock.mock.calls.filter(([u]) => u === "/auth/me")).toHaveLength(3));
    expectDraftsKept(window.sessionStorage);

    first.unmount();
    const qc2 = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc2}>
        <UserProvider><Who /></UserProvider>
      </QueryClientProvider>,
    );
    expect(await screen.findByText("alice")).toBeInTheDocument();
    expectDraftsKept(window.sessionStorage);
    expectNonDraftsKept();
  });

  it("chatter drafts survive normal reload, /chatter/me session refresh, and Creator switch", async () => {
    seedAllDrafts(false);
    function ChatterWho() {
      const { chatter } = useChatter();
      return <span data-testid="chatter-who">{chatter?.username ?? "none"}</span>;
    }
    const qc1 = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const first = render(
      <QueryClientProvider client={qc1}>
        <ChatterProvider><ChatterWho /></ChatterProvider>
      </QueryClientProvider>,
    );
    expect(await screen.findByText("carol")).toBeInTheDocument();

    act(() => { void qc1.refetchQueries({ queryKey: ["chatter", "self"], exact: true }); });
    await waitFor(() => expect(fetchMock.mock.calls.filter(([u]) => u === "/chatter/me")).toHaveLength(2));
    expectDraftsKept(window.sessionStorage);

    window.localStorage.setItem("chatterly:scope", "model:200");
    act(() => {
      window.dispatchEvent(new StorageEvent("storage", { key: "chatterly:scope", newValue: "model:200" }));
    });
    expectDraftsKept(window.sessionStorage);

    first.unmount();
    const qc2 = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc2}>
        <ChatterProvider><ChatterWho /></ChatterProvider>
      </QueryClientProvider>,
    );
    expect(await screen.findByText("carol")).toBeInTheDocument();
    expectDraftsKept(window.sessionStorage);
    expectNonDraftsKept();
  });

  async function renderExpiredChatterLogin(withOwnerSnapshot: boolean) {
    seedAllDrafts(true);
    if (withOwnerSnapshot) writeAuthSnapshot(ALICE);
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <UserProvider>
          <ChatterProvider>
            <ChatterLogin />
          </ChatterProvider>
        </UserProvider>
      </QueryClientProvider>,
    );
    await waitFor(() => expect(fetchMock.mock.calls.some(([u]) => u === "/auth/me")).toBe(true));
    await waitFor(() => expect(fetchMock.mock.calls.some(([u]) => u === "/chatter/me")).toBe(true));
    expectDraftsKept(window.sessionStorage);
    fireEvent.change(screen.getByLabelText("Username"), { target: { value: "hannah.k" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "secret-pw" } });
    fireEvent.submit(screen.getByRole("button", { name: "Sign in" }).closest("form")!);
  }

  it("expired owner session followed by /chatter-login 2FA verify wipes all draft prefixes and broadcasts auth change", async () => {
    const posted: unknown[] = [];
    class FakeBroadcastChannel {
      postMessage(msg: unknown) { posted.push(msg); }
      close() {}
    }
    vi.stubGlobal("BroadcastChannel", FakeBroadcastChannel);
    fetchMock.mockImplementation(async (url: string) => {
      if (url === "/auth/me" || url === "/chatter/me") return jsonRes(null, 401);
      if (url === "/chatter/login") return jsonRes({ two_factor: "verify", ticket: "t-owner", username: "hannah.k" });
      if (url === "/auth/2fa/login") return jsonRes({ kind: "chatter" });
      return jsonRes([]);
    });

    await renderExpiredChatterLogin(true);
    const codeInput = await screen.findByLabelText("Verification code");
    fireEvent.change(codeInput, { target: { value: "123456" } });
    fireEvent.submit(codeInput.closest("form")!);

    await waitFor(() => expect(replace).toHaveBeenCalledWith("/"));
    expectDraftsGone(window.sessionStorage);
    expectDraftsGone(window.localStorage);
    expect(window.localStorage.getItem(AUTH_SNAPSHOT_KEY)).toBeNull();
    expectNonDraftsKept();
    expect(posted).toEqual(expect.arrayContaining([expect.objectContaining({ type: "auth-changed" })]));
  });

  it("expired chatter session followed by /chatter-login 2FA verify wipes all draft prefixes", async () => {
    fetchMock.mockImplementation(async (url: string) => {
      if (url === "/auth/me" || url === "/chatter/me") return jsonRes(null, 401);
      if (url === "/chatter/login") return jsonRes({ two_factor: "verify", ticket: "t-chatter", username: "hannah.k" });
      if (url === "/auth/2fa/login") return jsonRes({ kind: "chatter" });
      return jsonRes([]);
    });

    await renderExpiredChatterLogin(false);
    const codeInput = await screen.findByLabelText("Verification code");
    fireEvent.change(codeInput, { target: { value: "654321" } });
    fireEvent.submit(codeInput.closest("form")!);

    await waitFor(() => expect(replace).toHaveBeenCalledWith("/"));
    expectDraftsGone(window.sessionStorage);
    expectDraftsGone(window.localStorage);
    expectNonDraftsKept();
  });

  it("expired session followed by /chatter-login required 2FA setup wipes all draft prefixes", async () => {
    const uri = "otpauth://totp/App:hannah.k?secret=JBSWY3DPEHPK3PXP&issuer=App";
    fetchMock.mockImplementation(async (url: string) => {
      if (url === "/auth/me" || url === "/chatter/me") return jsonRes(null, 401);
      if (url === "/chatter/login") return jsonRes({ two_factor: "setup", ticket: "t-setup", username: "hannah.k" });
      if (url === "/auth/2fa/init") return jsonRes({ secret: "JBSWY3DPEHPK3PXP", otpauth_uri: uri, enrol_token: "enrol-1" });
      if (url === "/auth/2fa/activate") return jsonRes({ recovery_codes: ["AAAA-1111"], kind: "chatter" });
      return jsonRes([]);
    });

    await renderExpiredChatterLogin(false);
    await screen.findByLabelText("Setup key");
    const codeInput = screen.getByLabelText("Step 3. Enter verification code");
    fireEvent.change(codeInput, { target: { value: "111222" } });
    fireEvent.submit(codeInput.closest("form")!);
    fireEvent.click(await screen.findByRole("button", { name: "Continue" }));

    await waitFor(() => expect(replace).toHaveBeenCalledWith("/"));
    expectDraftsGone(window.sessionStorage);
    expectDraftsGone(window.localStorage);
    expectNonDraftsKept();
  });
});
