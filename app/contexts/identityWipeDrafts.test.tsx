import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { QueryClient, QueryClientProvider, onlineManager, useQuery } from "@tanstack/react-query";

import AuthGate from "@/components/auth/AuthGate";
import ChatterLogin from "@/components/auth/ChatterLogin";
import SecurityPersonalTab from "@/components/settings/SecurityPersonalTab";
import { ChatterProvider, useChatter } from "@/contexts/ChatterContext";
import { clearIdentityMemory, UserProvider, useUser, wipeIdentityStorage } from "@/contexts/UserContext";
import { REVALIDATE_COOLDOWN_MS } from "@/contexts/userSessionReducer";
import { AUTH_SNAPSHOT_KEY, writeAuthSnapshot } from "@/lib/authSnapshot";
import { registerIdentityReset } from "@/lib/identityReset";
import { resetInline } from "@/lib/inlineBoot";
import { applyScript, chatDraftKey } from "@/lib/ofMirrorChat";
import { massDraftKey, tickMassList } from "@/lib/ofMirrorMass";
import { loadVaultPick, vaultPickKey } from "@/lib/ofMirrorPick";
import { draftKey, saveDraft } from "@/lib/ofMirrorPostDraft";
import { clearPersistedCache } from "@/lib/rqPersister";
import { forgetPush } from "@/lib/webPush";

vi.mock("next/navigation", () => ({
  usePathname: () => "/messages-pro",
  useRouter: () => ({ replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(""),
}));
vi.mock("@/lib/rqPersister", () => ({ clearPersistedCache: vi.fn(async () => {}) }));
vi.mock("@/lib/webPush", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/webPush")>()),
  forgetPush: vi.fn(async () => {}),
}));

const ALICE = { user_id: "u1", username: "alice" };
const BOB = { user_id: "u2", username: "bob" };
const DANA = { chatter_id: "c2", username: "dana", display_name: null, color: null, owners: [] };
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

describe("a tab whose session ended and that then becomes someone", () => {
  type Session = { owner?: typeof ALICE; chatter?: typeof CAROL };
  const OWNER_KEY = "oi:draft-owner";
  const A_QUERY = ["messages", "100", 7];
  let session: Session;
  let login: ReturnType<typeof useUser>["login"];

  function Who() {
    const { user, boot, login: ownerLogin } = useUser();
    const { chatter, loading } = useChatter();
    login = ownerLogin;
    return <span data-testid="who">{user?.username ?? chatter?.username ?? (boot === "settled" && !loading ? "nobody" : "loading")}</span>;
  }

  function mountTab() {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const view = render(
      <QueryClientProvider client={qc}>
        <UserProvider><ChatterProvider><Who /></ChatterProvider></UserProvider>
      </QueryClientProvider>,
    );
    return { qc, unmount: view.unmount };
  }

  const shows = (name: string) => waitFor(() => expect(screen.getByTestId("who")).toHaveTextContent(name));
  const otherTabSignsIn = (next: Session) => {
    session = next;
    act(() => { window.dispatchEvent(new StorageEvent("storage", { key: AUTH_SNAPSHOT_KEY })); });
  };

  async function expiredTabOf(first: Session, name: string) {
    session = first;
    const before = mountTab();
    await shows(name);
    seedAllDrafts(false);
    before.unmount();
    session = {};
    const { qc } = mountTab();
    await shows("nobody");
    qc.setQueryData(A_QUERY, [{ id: 1 }]);
    expectDraftsKept(window.sessionStorage);
    return qc;
  }

  async function answer(url: string): Promise<Response> {
    if (url === "/auth/me") return session.owner ? jsonRes(session.owner) : jsonRes(null, 401);
    if (url === "/chatter/me") return session.chatter ? jsonRes(session.chatter) : jsonRes(null, 401);
    if (url === "/auth/login") return jsonRes(BOB);
    return jsonRes([]);
  }

  beforeEach(() => {
    session = {};
    fetchMock.mockImplementation(answer);
  });

  it.each<[string, Session, string, Session, string, string]>([
    ["owner -> another owner", { owner: ALICE }, "alice", { owner: BOB }, "bob", "u:u2"],
    ["chatter -> another chatter", { chatter: CAROL }, "carol", { chatter: DANA }, "dana", "c:c2"],
    ["owner -> chatter", { owner: ALICE }, "alice", { chatter: CAROL }, "carol", "c:c1"],
    ["chatter -> owner", { chatter: CAROL }, "carol", { owner: ALICE }, "alice", "u:u1"],
  ])("%s, signed in from another tab: drafts and cached reads of the first are gone", async (_name, first, firstName, next, nextName, stamp) => {
    const qc = await expiredTabOf(first, firstName);
    otherTabSignsIn(next);
    await shows(nextName);
    expectDraftsGone(window.sessionStorage);
    expect(qc.getQueryData(A_QUERY)).toBeUndefined();
    expect(window.sessionStorage.getItem(OWNER_KEY)).toBe(stamp);
    expectNonDraftsKept();
  });

  it.each<[string, Session, string]>([
    ["owner", { owner: ALICE }, "alice"],
    ["chatter", { chatter: CAROL }, "carol"],
  ])("the same %s signing in again from another tab keeps every draft", async (_name, who, name) => {
    const qc = await expiredTabOf(who, name);
    otherTabSignsIn(who);
    await shows(name);
    expectDraftsKept(window.sessionStorage);
    expect(qc.getQueryData(A_QUERY)).toEqual([{ id: 1 }]);
    expectNonDraftsKept();
  });

  it("a browser with both cookies: /chatter/me answering before /auth/me does not take the owner's drafts", async () => {
    session = { owner: ALICE, chatter: CAROL };
    const before = mountTab();
    await shows("alice");
    seedAllDrafts(false);
    before.unmount();
    writeAuthSnapshot(null);
    let answerOwner!: () => void;
    fetchMock.mockImplementation((url: string) => (url === "/auth/me"
      ? new Promise<Response>((r) => { answerOwner = () => r(jsonRes(ALICE)); })
      : answer(url)));
    mountTab();
    await shows("carol");
    expectDraftsKept(window.sessionStorage);
    await act(async () => { answerOwner(); });
    await shows("alice");
    expectDraftsKept(window.sessionStorage);
  });

  it("a password sign-in as someone else wipes the memory once", async () => {
    await expiredTabOf({ owner: ALICE }, "alice");
    const wiped = vi.fn();
    registerIdentityReset(wiped);
    await act(async () => { await login("bob", "secret-pw"); });
    await shows("bob");
    expectDraftsGone(window.sessionStorage);
    expect(wiped).toHaveBeenCalledTimes(1);
    expect(window.sessionStorage.getItem(OWNER_KEY)).toBe("u:u2");
  });

  it("a live chatter change wipes the memory once and leaves the tab stamped for the new chatter", async () => {
    session = { chatter: CAROL };
    mountTab();
    await shows("carol");
    seedAllDrafts(false);
    const wiped = vi.fn();
    registerIdentityReset(wiped);
    otherTabSignsIn({ chatter: DANA });
    await shows("dana");
    expectDraftsGone(window.sessionStorage);
    expect(wiped).toHaveBeenCalledTimes(1);
    expect(window.sessionStorage.getItem(OWNER_KEY)).toBe("c:c2");
  });
});

describe("the gate of a reloaded tab, /auth/me and /chatter/me answered one by one", () => {
  const OWNER_KEY = "oi:draft-owner";
  const READ = ["messages", "100", 7];
  const json401 = () => jsonRes(null, 401);
  const waiting = new Map<string, () => void>();
  const answers = new Map<string, () => Response>();
  let mounts: { pick: number[]; read: string }[];

  function Shell() {
    const [pick] = useState(() => loadVaultPick(window.sessionStorage, VAULT_PICK_KEY).ids);
    const { data } = useQuery({ queryKey: READ, queryFn: () => new Promise<string>(() => {}), staleTime: Infinity });
    const [first] = useState(() => ({ pick, read: data ?? "loading" }));
    if (!mounts.includes(first)) mounts.push(first);
    return <div>SHELL {data ?? "loading"} {pick.length}</div>;
  }

  async function reload(stamp: string | null, seed: (qc: QueryClient) => void = () => {}) {
    seedAllDrafts(false);
    if (stamp) window.sessionStorage.setItem(OWNER_KEY, stamp);
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    qc.setQueryData(READ, "read of the last person");
    seed(qc);
    render(
      <QueryClientProvider client={qc}>
        <UserProvider><ChatterProvider><AuthGate><Shell /></AuthGate></ChatterProvider></UserProvider>
      </QueryClientProvider>,
    );
    await act(async () => { await new Promise((r) => setTimeout(r, 5)); });
  }

  const answer = (url: string, res: () => Response) => act(async () => {
    answers.set(url, res);
    waiting.get(url)?.();
    await new Promise((r) => setTimeout(r, 5));
  });
  const shell = () => screen.queryByText(/^SHELL/)?.textContent ?? null;

  beforeEach(() => {
    mounts = [];
    waiting.clear();
    answers.clear();
    fetchMock.mockImplementation((url: string) => {
      if (url !== "/auth/me" && url !== "/chatter/me") return Promise.resolve(jsonRes([]));
      return new Promise<Response>((resolve, reject) => {
        waiting.set(url, () => { try { resolve(answers.get(url)!()); } catch (e) { reject(e); } });
      });
    });
  });

  it.each(["c:c1", "u:u1"])("stamp of %s, chatter answered first: closed until /auth/me answers, then open with nothing of theirs", async (stamp) => {
    await reload(stamp);
    await answer("/chatter/me", () => jsonRes(DANA));
    expect(shell()).toBeNull();
    expectDraftsKept(window.sessionStorage);
    await answer("/auth/me", json401);
    expect(shell()).toBe("SHELL loading 0");
    expect(mounts).toEqual([{ pick: [], read: "loading" }]);
    expectDraftsGone(window.sessionStorage);
    expect(window.sessionStorage.getItem(OWNER_KEY)).toBe("c:c2");
    expectNonDraftsKept();
  });

  it.each([["the same person", "c:c2"], ["nobody", null]])("stamp of %s: open as soon as /chatter/me answers, drafts kept", async (_name, stamp) => {
    await reload(stamp);
    await answer("/chatter/me", () => jsonRes(DANA));
    expect(shell()).toBe("SHELL read of the last person 1");
    await answer("/auth/me", json401);
    expect(shell()).toBe("SHELL read of the last person 1");
    expect(mounts).toHaveLength(1);
    expectDraftsKept(window.sessionStorage);
  });

  it("an owner over someone else's stamp opens with nothing of theirs, a painted one too", async () => {
    writeAuthSnapshot(BOB);
    await reload("u:u1");
    expect(shell()).toBe("SHELL loading 0");
    expect(mounts).toEqual([{ pick: [], read: "loading" }]);
    expectDraftsGone(window.sessionStorage);
  });

  const restored = (qc: QueryClient) => qc.setQueryData(["chatter", "self"], DANA, { updatedAt: Date.now() - 60_000 });

  it("a chatter restored from the saved cache over someone else's stamp waits for the live read", async () => {
    await reload("c:c1", restored);
    await answer("/auth/me", json401);
    expect(shell()).toBeNull();
    await answer("/chatter/me", () => jsonRes(DANA));
    expect(shell()).toBe("SHELL loading 0");
    expectDraftsGone(window.sessionStorage);
  });

  it.each<[string, () => Promise<unknown>]>([
    ["failed", () => answer("/chatter/me", () => jsonRes({}, 502))],
    ["paused offline", async () => {}],
  ])("that live read %s: the gate does not stay loading", async (name, chatterRead) => {
    if (name === "paused offline") onlineManager.setOnline(false);
    try {
      await reload("c:c1", restored);
      await answer("/auth/me", json401);
      await chatterRead();
      expect(shell()).toMatch(/^SHELL/);
    } finally {
      onlineManager.setOnline(true);
    }
  });

  it("a live read that pauses, then resumes, never closes a shell already open", async () => {
    onlineManager.setOnline(false);
    try {
      await reload("c:c1", restored);
      await answer("/auth/me", json401);
      expect(shell()).toMatch(/^SHELL/);
      onlineManager.setOnline(true);
      await act(async () => { await new Promise((r) => setTimeout(r, 5)); });
      expect(waiting.has("/chatter/me")).toBe(true);
      expect(shell()).toMatch(/^SHELL/);
      await answer("/chatter/me", () => jsonRes(DANA));
      expect(mounts).toHaveLength(1);
      expectDraftsGone(window.sessionStorage);
    } finally {
      onlineManager.setOnline(true);
    }
  });

  it("/auth/me slow over someone else's stamp: a signed-in chatter waits on the skeleton, never on the sign-in form", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true, advanceTimeDelta: 20 });
    try {
      await reload("c:c1");
      await answer("/chatter/me", () => jsonRes(DANA));
      await act(async () => { await vi.advanceTimersByTimeAsync(3_500); });
      expect(document.querySelector("[data-auth-blocked]")).toBeNull();
      expect(shell()).toBeNull();
      await answer("/auth/me", json401);
      expect(shell()).toBe("SHELL loading 0");
    } finally {
      vi.useRealTimers();
    }
  });

  it.each([
    ["502", () => jsonRes({}, 502)],
    ["403", () => jsonRes({}, 403)],
    ["no network", (): Response => { throw new TypeError("Failed to fetch"); }],
  ])("/auth/me fails at boot (%s): the chatter gets the tab without the last person's drafts", async (_name, res) => {
    await reload("c:c1");
    await answer("/chatter/me", () => jsonRes(DANA));
    await answer("/auth/me", res);
    expect(shell()).toBe("SHELL loading 0");
    expectDraftsGone(window.sessionStorage);
    expect(window.sessionStorage.getItem(OWNER_KEY)).toBe("c:c2");
  });
});
