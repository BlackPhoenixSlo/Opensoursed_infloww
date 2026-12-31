"use client";


import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { useQueryClient } from "@tanstack/react-query";

import {
  AUTH_SNAPSHOT_KEY, broadcastAuthChange, onAuthChange, readAuthSnapshotRecord, writeAuthSnapshot,
} from "@/lib/authSnapshot";
import { runIdentityResets } from "@/lib/identityReset";
import { dropStoredCaches } from "@/lib/storageSync";
import { clearInline, takeInline } from "@/lib/inlineBoot";
import { ME_PATH } from "@/lib/bootPaths";
import { forgetScreenBundles } from "@/lib/screenBundle";
import { isResolvedInboxGroupKey } from "@/lib/inboxGroupPicks";
import { isResolvedModelGroupKey } from "@/lib/modelGroups";
import { keptStorage } from "@/lib/chatSlots";
import { forgetScope } from "@/lib/screenEntry";
import { clearPersistedCache } from "@/lib/rqPersister";
import { forgetPush } from "@/lib/webPush";
import { setPerfIdentity, suspendSseIdentity } from "@/lib/perfIdentity";
import { isTwoFactorChallenge, postAuthJSON, TwoFactorRequired, type TwoFactorChallenge } from "@/lib/twoFactor";

import {
  decideUserSession, initialUserSession, probeAction,
  type AuthBanner, type BootStatus, type MeOutcome, type UserSessionAction,
} from "./userSessionReducer";
import { hardNavFor } from "@/lib/reloadCause";

const IDENTITY_PRESERVE_KEYS = new Set<string>([
  "chatterly:theme",
  "chatterly:push-native-endpoint",
  "chatterly:share_token",
  "chatterly:chunk-reload-attempted",
  "chatterly:chunk-reload-count",
  "chatterly:emoji_recents",
  "chatterly:chat-sort-mode",
  "chatterly:fan-drawer-default-open",
  "chatterly:compact-media",
  "chatterly:fan-list-chips",
]);

export interface ImpersonatingDTO {
  real_user_id: string;
  real_username: string;
}

export interface AuthedUserDTO {
  user_id: string;
  username: string;
  is_admin?: boolean;
  /** Present when the founder is currently viewing this user via the
   *  /admin/impersonate overlay. The relay restricts the session to
   *  read-only requests while this is non-null. */
  impersonating?: ImpersonatingDTO | null;
  created_at?: string | null;
}

interface UserContextValue {
  user: AuthedUserDTO | null;
  boot: BootStatus;
  banner: AuthBanner | null;
  formUp: boolean;
  loading: boolean;
  retry: () => void;
  login: (username: string, password: string) => Promise<AuthedUserDTO>;
  register: (username: string, password: string) => Promise<AuthedUserDTO>;
  logout: () => Promise<void>;
  startImpersonating: (userId: string, adminPassword: string) => Promise<void>;
  stopImpersonating: () => Promise<void>;
  clearUserLocally: () => void;
}

const UserContext = createContext<UserContextValue | null>(null);

const IDENTITY_DRAFT_PREFIXES = [
  "mp:draft:",
  "oi:mass:",
  "oi:chat:",
  "oi:new-post:",
  "oi:vault-pick:",
  "oi:draft-owner",
] as const;

function isIdentityDraftKey(key: string): boolean {
  for (const prefix of IDENTITY_DRAFT_PREFIXES) {
    if (key.startsWith(prefix)) return true;
  }
  return false;
}

function sweepSessionDrafts(): void {
  if (typeof window === "undefined") return;
  try {
    const victims: string[] = [];
    for (let i = 0; i < window.sessionStorage.length; i++) {
      const k = window.sessionStorage.key(i);
      if (k && isIdentityDraftKey(k)) victims.push(k);
    }
    for (const k of victims) window.sessionStorage.removeItem(k);
  } catch { }
}

export function clearIdentityMemory(): void {
  clearInline();
  forgetScreenBundles();
  sweepSessionDrafts();
  runIdentityResets();
}

export function wipeIdentityStorage(): Promise<void> {
  for (const storage of [
    typeof window !== "undefined" ? window.localStorage : null,
    typeof window !== "undefined" ? window.sessionStorage : null,
  ]) {
    if (!storage) continue;
    try {
      const victims: string[] = [];
      for (let i = 0; i < storage.length; i++) {
        const k = storage.key(i);
        if (!k) continue;
        const draft = isIdentityDraftKey(k);
        if (!draft && !k.startsWith("chatterly:") && !k.startsWith("chatterly-")) continue;
        if (!draft && (IDENTITY_PRESERVE_KEYS.has(k) || isResolvedInboxGroupKey(k) || isResolvedModelGroupKey(k) || keptStorage(k))) continue;
        victims.push(k);
      }
      for (const k of victims) storage.removeItem(k);
    } catch { }
  }
  dropStoredCaches();
  forgetScope();
  return clearPersistedCache();
}

function clearTabIdentityMemory(queryClient: ReturnType<typeof useQueryClient>): void {
  clearIdentityMemory();
  // Cancel first so in-flight onSuccess cannot re-seed the cache with the previous identity.
  try { queryClient.cancelQueries(); } catch { }
  try { queryClient.clear(); } catch { }
}

function wipeIdentityCaches(queryClient: ReturnType<typeof useQueryClient>): Promise<void> {
  clearTabIdentityMemory(queryClient);
  const wiped = wipeIdentityStorage();
  try {
    if (typeof navigator !== "undefined" && "serviceWorker" in navigator) {
      navigator.serviceWorker.getRegistration().then((reg) => {
        const sw = reg?.active;
        // Closes the manual-snoop hole: the next user on this browser could read the previous user's cached images.
        if (sw) sw.postMessage({ type: "clear-cache" });
      }).catch(() => { });
    }
  } catch { }
  return wiped;
}

export function identityKey(u: AuthedUserDTO | null): string | null {
  if (!u?.user_id) return null;
  return u.impersonating?.real_user_id ? `${u.user_id}:${u.impersonating.real_user_id}` : u.user_id;
}

const ME_TIMEOUT_MS = 15_000;
const ME_SLOW_MS = 3_000;

async function readMe(dropUnusedInline = false): Promise<MeOutcome> {
  try {
    const inline = takeInline(ME_PATH);
    const fromInline = inline && await inline;
    if (!fromInline && dropUnusedInline) clearInline();
    const r = fromInline ?? await fetch(ME_PATH, {
      credentials: "same-origin",
      headers: { Accept: "application/json" },
      signal: AbortSignal.timeout(ME_TIMEOUT_MS),
    });
    if (!r.ok) return { type: "refused", status: r.status };
    const body = (await r.json()) as AuthedUserDTO | null;
    return { type: "answered", user: body && body.user_id ? body : null };
  } catch (error) {
    return { type: "netError", error };
  }
}

export function UserProvider({ children }: { children: React.ReactNode }) {
  const [session, setSession] = useState(initialUserSession);
  const sessionRef = useRef(initialUserSession);
  const probeGen = useRef(0);
  const queryClient = useQueryClient();

  const send = useCallback(function send(action: UserSessionAction) {
    const prev = sessionRef.current;
    const { state, effects } = decideUserSession(prev, action);
    sessionRef.current = state;
    if (action.type === "revalidateStart" && action.force) suspendSseIdentity();
    const hadWipe = effects.some((fx) => fx.type === "wipeCaches");
    const prevKey = identityKey(prev.user);
    const nextKey = identityKey(state.user);
    if (!hadWipe && prevKey && prevKey !== nextKey && (action.type === "revalidateOk" || action.type === "revalidateAuthErr")) {
      clearTabIdentityMemory(queryClient);
    }
    for (const fx of effects) {
      switch (fx.type) {
        case "wipeCaches": void wipeIdentityCaches(queryClient); break;
        case "dropInline": clearInline(); forgetScreenBundles(); break;
        case "snapshot": writeAuthSnapshot(fx.user); break;
        case "dropProbes": probeGen.current += 1; break;
        case "retryBoot": {
          const gen = probeGen.current;
          setTimeout(() => { if (gen === probeGen.current) send({ type: "bootStart", snapshot: null }); }, fx.ms);
          break;
        }
        case "fetchMe": {
          const gen = probeGen.current;
          const phase = fx.phase;
          const slow = setTimeout(() => { if (gen === probeGen.current) send({ type: "probeSlow" }); }, ME_SLOW_MS);
          void readMe(phase === "boot").then((o) => {
            clearTimeout(slow);
            if (gen === probeGen.current) send(probeAction(phase, o, Date.now()));
          });
          break;
        }
      }
    }
    if (
      action.type === "bootOk"
      || action.type === "bootAuthErr"
      || action.type === "revalidateOk"
      || action.type === "revalidateAuthErr"
      || action.type === "confirmed"
      || action.type === "logout"
    ) {
      setPerfIdentity("user", state.user?.user_id ?? null, state.user?.impersonating?.real_user_id ?? null, true);
    } else if (action.type === "bootStart" || action.type === "unconfirmed") {
      setPerfIdentity("user", state.user?.user_id ?? null, state.user?.impersonating?.real_user_id ?? null, false);
    }
    if (state !== prev) setSession(state);
  }, [queryClient]);

  useEffect(() => {
    // In the effect, not a lazy useState: the server has no localStorage, so seeding first render would be a hydration mismatch.
    send({ type: "bootStart", snapshot: readAuthSnapshotRecord()?.user ?? null });
  }, [send]);

  useEffect(() => {
    const hidden = () => typeof document !== "undefined" && document.visibilityState === "hidden";
    const revalidate = (force = false) => send({ type: "revalidateStart", hidden: hidden(), now: Date.now(), force });
    const onFocus = () => revalidate(false);
    const onVisibility = () => {
      if (typeof document !== "undefined" && document.visibilityState === "visible") revalidate(false);
    };
    const onStorage = (e: StorageEvent) => {
      if (e.key === AUTH_SNAPSHOT_KEY || e.key === null) revalidate(true);
    };
    const offAuth = onAuthChange(() => revalidate(true));
    window.addEventListener("focus", onFocus);
    document.addEventListener("visibilitychange", onVisibility);
    window.addEventListener("storage", onStorage);
    return () => {
      window.removeEventListener("focus", onFocus);
      document.removeEventListener("visibilitychange", onVisibility);
      window.removeEventListener("storage", onStorage);
      offAuth();
    };
  }, [send]);

  const retry = useCallback(() => send({ type: "bootStart", snapshot: null }), [send]);

  const adoptAnswer = useCallback(
    (u: AuthedUserDTO | null) => send(u ? { type: "confirmed", user: u, at: Date.now() } : { type: "logout", at: Date.now() }),
    [send],
  );

  const login = useCallback(async (username: string, password: string) => {
    const dto = await postAuthJSON<AuthedUserDTO | TwoFactorChallenge>("/auth/login", { username, password });
    if (isTwoFactorChallenge(dto)) throw new TwoFactorRequired(dto);
    void wipeIdentityCaches(queryClient);
    send({ type: "confirmed", user: dto, at: Date.now() });
    broadcastAuthChange();
    return dto;
  }, [queryClient, send]);

  const clearUserLocally = useCallback(() => {
    void wipeIdentityCaches(queryClient);
    send({ type: "logout", at: Date.now() });
    broadcastAuthChange();
  }, [queryClient, send]);

  const register = useCallback(async (username: string, password: string) => {
    const dto = await postAuthJSON<AuthedUserDTO>("/auth/register", { username, password });
    void wipeIdentityCaches(queryClient);
    send({ type: "confirmed", user: dto, at: Date.now() });
    broadcastAuthChange();
    return dto;
  }, [queryClient, send]);

  const logout = useCallback(async () => {
    await forgetPush();
    try { await postAuthJSON<unknown>("/auth/logout", {}); } catch { }
    const wiped = wipeIdentityCaches(queryClient);
    send({ type: "logout", at: Date.now() });
    broadcastAuthChange();
    await wiped;
    if (typeof window !== "undefined") {
      // replace, not assign: back must not return to the signed-in URL.
      hardNavFor("logout", "/");
    }
  }, [queryClient, send]);

  const startImpersonating = useCallback(
    async (userId: string, adminPassword: string) => {
      const dto = await postAuthJSON<{ impersonating: { user_id: string; username: string } }>(
        "/admin/impersonate",
        { user_id: userId, admin_password: adminPassword },
      );
      broadcastAuthChange();
      void wipeIdentityCaches(queryClient);
      const me = await readMe();
      if (me.type === "netError") {
        send({ type: "revalidateStart", hidden: false, now: Date.now(), force: true });
        throw me.error;
      }
      if (me.type === "answered") {
        adoptAnswer(me.user);
      } else {
        send({
          // Not confirmed: this identity was never confirmed by the server, so no snapshot may paint it.
          type: "unconfirmed",
          user: { user_id: dto.impersonating.user_id, username: dto.impersonating.username },
          at: Date.now(),
        });
      }
    },
    [queryClient, send, adoptAnswer],
  );

  const stopImpersonating = useCallback(async () => {
    try {
      await fetch("/admin/impersonate", {
        method: "DELETE",
        credentials: "same-origin",
        headers: { Accept: "application/json" },
      });
    } catch { }
    void wipeIdentityCaches(queryClient);
    const me = await readMe();
    if (me.type === "answered") adoptAnswer(me.user);
    else send({ type: "revalidateStart", hidden: false, now: Date.now(), force: true });
    broadcastAuthChange();
  }, [queryClient, adoptAnswer, send]);

  const { user, boot, banner, formUp } = session;
  const value = useMemo<UserContextValue>(
    () => ({
      user, boot, banner, formUp, loading: boot === "probing" && !user, retry,
      login, register, logout, startImpersonating, stopImpersonating, clearUserLocally,
    }),
    [user, boot, banner, formUp, retry, login, register, logout, startImpersonating, stopImpersonating, clearUserLocally],
  );

  return <UserContext.Provider value={value}>{children}</UserContext.Provider>;
}

export function useUser(): UserContextValue {
  const ctx = useContext(UserContext);
  if (!ctx) throw new Error("useUser called outside <UserProvider>");
  return ctx;
}

export function useOptionalUser(): UserContextValue | null {
  return useContext(UserContext);
}
