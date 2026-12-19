"use client";


import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";

import { useScope, useScopeHydrated } from "@/contexts/ScopeContext";
import { useAccounts } from "@/hooks/useAccounts";
import { usePrincipalId } from "@/hooks/useEmployeeKey";
import { lazyModule } from "@/lib/lazyModule";
import { useNoClickModule } from "@/lib/noClickModule";
import { AUTOMATION_PAGES, firstPage, isPlatformPage, platformOfPath } from "@/lib/nav";
import {
  accountPlatform, foreignCreator, getPlatform, hasSession, onPlatformChange, platformRow, setPlatform, usePlatform,
} from "@/lib/platform";

const loadAddCreatorModal = () => import("@/components/setup/AddCreatorModal").then((m) => m.default);
type AddCreatorModalType = Awaited<ReturnType<typeof loadAddCreatorModal>>;
// Lazy: the Add creator flow (~47 KB) is only needed after "Log in"; not next/dynamic, whose Suspense reveal shows a blank ~300 ms.
const creatorFlow = lazyModule(() => import("@/components/setup/creatorFlow"));

const CREATOR_PAGES: readonly string[] = AUTOMATION_PAGES;

export const LOAD_FAILED_LINE = "Couldn't load the login — reload the page.";

export function PlatformSync() {
  const pathname = usePathname() ?? "/";
  const router = useRouter();
  const { data, isSuccess, isPlaceholderData, isFetchedAfterMount } = useAccounts();
  const accounts = data?.accounts;
  const { scope, setScope } = useScope();
  const hydrated = useScopeHydrated();
  const platform = usePlatform();
  const principalId = usePrincipalId();
  const [checked, setChecked] = useState<string | null>(null);
  const pathRef = useRef(pathname);
  useEffect(() => {
    pathRef.current = pathname;
  }, [pathname]);

  useEffect(
    () =>
      onPlatformChange((p) => {
        const owner = platformOfPath(pathRef.current);
        if (owner && owner !== p) router.push(firstPage(p));
      }),
    [router],
  );

  const loaded = isSuccess && !isPlaceholderData ? accounts : undefined;
  const creator = useSearchParams()?.get("creator") ?? null;
  const synced = useRef<string | null>(null);
  useEffect(() => {
    const at = `${pathname}?${creator ?? ""}`;
    if (synced.current === at) return;
    const owner = platformOfPath(pathname);
    const waits = !!owner && owner !== getPlatform() && !!creator && CREATOR_PAGES.includes(pathname);
    if (waits && !loaded) return;
    synced.current = at;
    if (!owner || owner === getPlatform()) return;
    if (waits) {
      const a = loaded!.find((x) => x.id === creator);
      if (a && platformRow(accountPlatform(a))?.managerPath) return;
    }
    setPlatform(owner);
  }, [pathname, creator, loaded]);

  const rosterComplete = !data?.staleAccounts?.length && !data?.partial;
  const goneChecked = useRef<string | null>(null);
  const hiddenForeign = useRef<{ principalId: string; accountId: string } | null>(null);
  useEffect(() => {
    if (goneChecked.current === principalId || !hydrated || !loaded || !isFetchedAfterMount || !rosterComplete) return;
    goneChecked.current = principalId;
    const savedId = scope.kind === "model"
      ? scope.accountId
      : (hiddenForeign.current?.principalId === principalId ? hiddenForeign.current.accountId : null);
    hiddenForeign.current = null;
    if (savedId && ![...loaded, ...(data?.watchers ?? [])].some((a) => a.id === savedId)) {
      setScope({ kind: "all" });
    }
  }, [principalId, hydrated, loaded, isFetchedAfterMount, rosterComplete, data, scope, setScope]);

  useEffect(() => {
    const now = getPlatform();
    const key = `${principalId}:${now}`;
    if (checked === key || !isSuccess || isPlaceholderData || !accounts || !hydrated) return;
    setChecked(key);
    if (scope.kind !== "model") return;
    if (foreignCreator(accounts, scope.accountId, now)) {
      if (goneChecked.current !== principalId) hiddenForeign.current = { principalId, accountId: scope.accountId };
      setScope({ kind: "all" }, { persist: false });
    }
  }, [checked, principalId, platform, isSuccess, isPlaceholderData, accounts, hydrated, scope, setScope]);

  return null;
}

export default function PlatformGate() {
  const pathname = usePathname() ?? "/";
  const platform = usePlatform();
  const accountsQ = useAccounts();

  const [dismissed, setDismissed] = useState<string | null>(null);
  const [login, setLogin] = useState<"idle" | "pending" | "failed">("idle");
  const [AddCreatorModal, setAddCreatorModal] = useState<AddCreatorModalType | null>(null);
  const accounts = accountsQ.data?.accounts;
  const row = platformRow(platform);
  const noSession =
    !!accounts && !accounts.some((a) => accountPlatform(a) === platform && a.has_session && !a.session_dead_at);
  const onPage = hasSession(row) && isPlatformPage(platform, pathname);
  const prompt = onPage && noSession && dismissed !== pathname;
  const load = useCallback(
    () => void loadAddCreatorModal().then(
      (m) => setAddCreatorModal(() => m),
      // A production (Turbopack) build keeps a failed chunk failed until reload (measured), hence "reload the page".
      () => setLogin((s) => (s === "pending" ? "failed" : s)),
    ),
    [],
  );
  useEffect(() => {
    if (prompt) load();
  }, [prompt, load]);
  const flow = useNoClickModule(creatorFlow, "creator_flow", prompt, onPage);
  const dismiss = () => { setLogin("idle"); setDismissed(pathname); };

  if (login === "pending" && AddCreatorModal) {
    return <AddCreatorModal extInstalled={null} at={row.relink} onClose={dismiss} />;
  }
  if (!prompt || !flow) return null;
  const { FlowButton, FlowModal, T } = flow;
  return (
    <FlowModal
      title={`${row.label} Login`}
      onClose={dismiss}
      footer={
        <>
          <FlowButton onClick={dismiss}>{T.cancel}</FlowButton>
          <FlowButton primary onClick={() => { setLogin("pending"); load(); }}>Log in</FlowButton>
        </>
      }
    >
      <p className="text-sm">{row.sessionPrompt}</p>
      {login === "failed" && !AddCreatorModal && <p role="alert" className="mt-2 text-sm text-err">{LOAD_FAILED_LINE}</p>}
    </FlowModal>
  );
}
