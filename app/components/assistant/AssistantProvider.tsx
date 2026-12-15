"use client";

import { createContext, useCallback, useContext, useEffect, useLayoutEffect, useMemo, useReducer, useRef, useState, type ReactNode } from "react";
import { usePathname, useRouter } from "next/navigation";

import { useOptionalChatter } from "@/contexts/ChatterContext";
import { useEmployee } from "@/contexts/EmployeeContext";
import { useOptionalUser } from "@/contexts/UserContext";
import { useAppCreator } from "@/contexts/PageCreatorContext";
import { useAccounts } from "@/hooks/useAccounts";
import { useTheme } from "@/hooks/useTheme";
import { useFlags } from "@/components/shell/useFlags";
import { cellMode } from "@/lib/cellFlag";
import { groupByCell } from "@/lib/cellInbox";
import { controlCell, loadCellMap, perRelay } from "@/lib/cellMap";
import { relay, relayFile, type AccountMeta, type RelayContext } from "@/lib/relay";
import { saveBlob } from "@/lib/saveFile";
import { fanDeepLinkHref, isPopoutRoute } from "@/lib/popoutRoute";
import { useAppliedSettings } from "@/lib/appliedSettings";
import { isChatterOnly } from "@/lib/session";
import { lazyModule, useLazyModule } from "@/lib/lazyModule";
import {
  appFocusOf, assistantReducer, canGeneralOf, HISTORY_LIMIT, historyFromParts, initialAssistantState,
  sendFocusOf, settledFrom, settledFromError, threadsOf, turnsOf,
  type AskResponse, type AssistantCore, type Focus, type HistoryRow, type ThreadSummary, type Turn,
} from "./assistantReducer";
import { AgentBridgeProvider, createAgentBridge, type AgentBridge } from "./agentBridge";
import { AssistantSlotContext, useAssistantSlotValue, type AssistantSlot } from "./assistantSlot";
import { type DoCallbacks } from "./DoMode";
import { type DoDraft } from "./doFlows";
import { exportRunBody } from "./doExport";
import { editApplyBody, editResultsOf } from "./massEdit";
import { doOfferOf, doRunReducer, draftFrom, initialDoRun, previousOf, type DoOffer, type DoRun } from "./doRunReducer";
import type { PrepassHit } from "./prepass";
type Prepass = typeof import("./prepass");
import { NO_SUPPORT, SUPPORT_POLL_MS, supportStatusOf, type SupportStatus } from "./supportReducer";

const doRunnerHost = lazyModule(() => import("./DoRunnerHost"));
export const prepassMod = lazyModule(() => import("./prepass"));
const EMPTY_TARGETS: ReturnType<typeof import("./prepass").commandLinks> = [];
const EMPTY_PAGES: ReadonlySet<string> = new Set();

const OPEN_KEY = "chatterly:assistant_open";

export const HELP_PATH = "/help-center";

export interface AssistantState extends Pick<AssistantCore, "hydrated" | "open" | "unread" | "active" | "held"> {
  toggle: () => void;
  ask: (question: string) => void;
  command: (question: string) => Promise<PrepassHit | null>;
  accountId: Focus | undefined;
  accounts: AccountMeta[];
  rosterLoaded: boolean;
  isUser: boolean;
  canChat: boolean;
  openPages: ReadonlySet<string>;
  canGeneral: boolean;
  appFocus: Focus;
  shown: Turn[];
  threads: ThreadSummary[];
  pick: (focus: Focus) => void;
  newChat: () => void;
  openThread: (t: ThreadSummary) => void;
  userName: string | null;
  doOffer: DoOffer;
  doRun: DoRun;
  enterDo: () => void;
  exitDo: () => void;
  sendDo: (request: string) => void;
  doFromQuestion: (question: string) => void;
  doCallbacks: DoCallbacks;
  support: SupportStatus;
  principal: string | null;
  markSupportRead: () => void;
}

// Not crypto.randomUUID: it needs a secure context and a phone on the LAN over http has none.
const newThreadId = () => `t${Date.now().toString(36)}${Math.random().toString(36).slice(2, 10)}`;

async function reportTarget(
  recipe: Record<string, unknown>,
  employeeId: number | null,
): Promise<{ ctx: RelayContext } | { error: string }> {
  if (!cellMode()) return { ctx: { employeeId } };
  const creators = Array.isArray(recipe.creators)
    ? recipe.creators.filter((c): c is string => typeof c === "string" && c.length > 0) : [];
  if (creators.length === 1) return { ctx: { employeeId, accountId: creators[0] } };
  const m = await loadCellMap();
  const groups = creators.length > 1 ? groupByCell(creators, m) : [];
  const cellId = creators.length > 1 && groups.length === 1 && groups[0][1].length === creators.length
    ? groups[0][0]
    : creators.length === 0 && m.cells.length === 1 ? m.cells[0] : null;
  if (cellId) return { ctx: { employeeId, cellId } };
  return { error: "Reports across multiple Cells aren't supported yet — ask for one Creator at a time." };
}

const AssistantContext = createContext<AssistantState | null>(null);
const NO_ACCOUNTS: AccountMeta[] = [];

export function AssistantProvider({
  children, bridge: externalBridge, slot,
}: { children?: ReactNode; bridge?: AgentBridge; slot?: AssistantSlot }) {
  const [state, dispatch] = useReducer(assistantReducer, initialAssistantState);
  const { hydrated, open, history, turns, unread, active, held } = state;
  const pathname = usePathname();
  const router = useRouter();
  const [doRun, doDispatch] = useReducer(doRunReducer, initialDoRun);
  const [ownBridge] = useState(() => externalBridge ?? createAgentBridge());
  const bridge = externalBridge ?? ownBridge;
  const [capsOf, setCapsOf] = useState<{ key: string; body: { can_do?: unknown; reason?: unknown } | null } | null>(null);
  const doThread = useRef<string | null>(null);
  useEffect(() => { dispatch({ type: "route", onHelpPage: pathname === HELP_PATH }); }, [pathname]);
  const nextId = useRef(0);

  const accountsQ = useAccounts();
  // Only fetched data is a roster: a chatter's loading query carries `accounts: []`, which would read as nothing connected.
  const owned = accountsQ.dataUpdatedAt > 0 ? accountsQ.data?.accounts : undefined;
  const { current } = useEmployee();
  const employeeId = current?.id ?? null;
  const user = useOptionalUser()?.user;
  const chatter = useOptionalChatter()?.chatter;
  const userName = user?.username ?? chatter?.username ?? null;
  const principal = user?.user_id ?? (chatter?.chatter_id ? `chatter:${chatter.chatter_id}` : null);
  useEffect(() => {
    dispatch({ type: "principal", id: principal });
    doDispatch({ type: "exit" });
    doThread.current = null;
  }, [principal]);

  const appFocus = useAppCreator();
  useEffect(() => { dispatch({ type: "scope", focus: appFocus }); }, [appFocus]);
  const ids = useMemo(() => owned?.map((a) => a.id) ?? null, [owned]);
  const isUser = !!user;
  useEffect(() => { dispatch({ type: "roster", ids, isUser }); }, [ids, isUser]);
  const accountId = sendFocusOf(state);

  useEffect(() => {
    let stored = false;
    try {
      stored = window.localStorage.getItem(OPEN_KEY) === "1";
    } catch {
    }
    dispatch({ type: "hydrate", open: stored });
  }, []);

  useEffect(() => {
    if (!hydrated) return;
    // Never persist the pre-hydration default.
    try { window.localStorage.setItem(OPEN_KEY, open ? "1" : "0"); } catch {}
  }, [hydrated, open]);

  const toggle = useCallback(() => dispatch({ type: "toggle" }), []);

  const [supportBy, setSupportBy] = useState<Record<string, SupportStatus>>({});
  const support = (principal && supportBy[principal]) || NO_SUPPORT;
  const loadSupport = useCallback((who: string) => {
    void Promise.resolve()
      .then(() => relay.get<unknown>("/admin/support/unread"))
      .then((body) => setSupportBy((cur) => ({ ...cur, [who]: supportStatusOf(body) })))
      .catch(() => {});
  }, []);
  useEffect(() => {
    if (hydrated && principal) loadSupport(principal);
  }, [hydrated, principal, loadSupport]);
  const supportOn = support.configured || !(principal && principal in supportBy);
  useEffect(() => {
    if (!supportOn || !principal) return;
    const id = window.setInterval(() => {
      if (document.visibilityState === "visible") loadSupport(principal);
    }, SUPPORT_POLL_MS);
    return () => window.clearInterval(id);
  }, [supportOn, principal, loadSupport]);
  const markSupportRead = useCallback(() => {
    if (principal) setSupportBy((cur) => (cur[principal] ? { ...cur, [principal]: { ...cur[principal], unread: 0 } } : cur));
  }, [principal]);

  const wantHistory = hydrated && (open || state.onHelpPage) && state.historyStatus === "idle";
  const asWho = state.principal;
  useEffect(() => {
    if (!wantHistory) return;
    dispatch({ type: "history_requested" });
    perRelay((cellId) => (cellId
      ? relay.get<{ turns: HistoryRow[] }>(`/admin/assistant/history?limit=${HISTORY_LIMIT}`, { cellId })
      : relay.get<{ turns: HistoryRow[] }>(`/admin/assistant/history?limit=${HISTORY_LIMIT}`)))
      .then((parts) => dispatch({ type: "history_loaded", turns: historyFromParts(parts), principal: asWho }))
      .catch(() => dispatch({ type: "history_failed" }));
  }, [wantHistory, asWho]);

  const ask = useCallback(async (question: string, sentByDo = false) => {
    if (accountId === undefined) return;
    const id = nextId.current++;
    const thread = active ?? newThreadId();
    dispatch({ type: "asked", id, question, ts: new Date().toISOString(), thread, accountId, fromDo: sentByDo });
    try {
      // No `role` or history in the body: the server derives who is asking from the session and reads the thread's earlier turns itself.
      const cellId = accountId ? null : await controlCell();
      const r = await relay.post<AskResponse>(
        "/admin/assistant/ask",
        accountId ? { question, account_id: accountId, thread_id: thread } : { question, thread_id: thread },
        { accountId, employeeId, ...(cellId ? { cellId } : {}) },
      );
      dispatch(settledFrom(id, r));
    } catch (e) {
      dispatch(settledFromError(id, e));
    }
  }, [accountId, employeeId, active]);

  const wantCaps = hydrated && (open || state.onHelpPage) && !!accountId;
  const capsKey = `${principal ?? ""}|${accountId ?? ""}`;
  useEffect(() => {
    if (!wantCaps || !accountId) return;
    let live = true;
    relay.get<{ can_do?: unknown; reason?: unknown }>(`/admin/assistant/do-caps?account_id=${encodeURIComponent(accountId)}`, { accountId, employeeId })
      .then((body) => { if (live) setCapsOf({ key: capsKey, body: body ?? null }); })
      .catch(() => {});
    return () => { live = false; };
  }, [wantCaps, accountId, employeeId, capsKey]);
  const doOffer = doOfferOf(capsOf && capsOf.key === capsKey ? capsOf.body : null, isUser);
  const navigate = useCallback((href: string) => router.push(href), [router]);
  const runnerMod = useLazyModule(doRunnerHost, doRun.phase !== "off");
  const editDraft = doRun.phase === "running" && doRun.draft.flow === "mass_edit" ? doRun.draft : null;
  const applied = useRef<DoDraft | null>(null);
  useEffect(() => {
    if (!editDraft || editDraft.flow !== "mass_edit" || !editDraft.slots || applied.current === editDraft) return;
    // One apply POST per started draft.
    applied.current = editDraft;
    const { slots, account_id: acct } = editDraft;
    relay.post<unknown>("/admin/assistant/edit/apply", editApplyBody(acct, slots), { accountId: acct, employeeId })
      .then((r) => doDispatch({ type: "applied", results: editResultsOf(r, slots) }))
      .catch((e: unknown) => doDispatch({ type: "fail", msg: e instanceof Error && e.message ? e.message : "The change didn't go through" }));
  }, [editDraft, employeeId]);
  const exportRun = doRun.phase === "running" && doRun.draft.flow === "report_export" ? doRun : null;
  const exportKey = exportRun ? `${exportRun.id}|${exportRun.attempt}` : null;
  const downloaded = useRef<string | null>(null);
  useEffect(() => {
    if (!exportRun || !exportKey || exportRun.draft.flow !== "report_export" || downloaded.current === exportKey) return;
    // Keyed on plan id + attempt: Try again is a new attempt of the same draft object, so an object key would hang it.
    downloaded.current = exportKey;
    const slots = exportRun.draft.slots;
    const body = exportRunBody(slots);
    if (!slots || !body) { doDispatch({ type: "fail", msg: "Some names didn't match — fix them and ask again" }); return; }
    Promise.resolve()
      .then(() => reportTarget(body.recipe, employeeId))
      .then((target) => {
        if ("error" in target) throw new Error(target.error);
        return relayFile("/admin/reports/run", target.ctx, body);
      })
      .then(async ({ blob, name }) => {
        const file = name || slots.filename;
        await saveBlob(file, blob);
        doDispatch({ type: "downloaded", file });
      })
      .catch((e: unknown) => doDispatch({ type: "fail", msg: e instanceof Error && e.message ? e.message : "The report didn't build" }));
    // eslint-disable-next-line react-hooks/exhaustive-deps -- once per (plan id, attempt), not per run object
  }, [exportKey, employeeId]);
  useEffect(() => { if (accountId !== undefined) doDispatch({ type: "focus", accountId }); }, [accountId]);
  const enterDo = useCallback(() => doDispatch({ type: "enter" }), []);
  const exitDo = useCallback(() => doDispatch({ type: "exit" }), []);
  const sendDo = useCallback(async (request: string) => {
    if (accountId === undefined) return;
    const id = newThreadId();
    const previous = previousOf(doRun);
    const thread = previous && doThread.current ? doThread.current : (doThread.current = newThreadId());
    doDispatch({ type: "draft", id, request, accountId });
    try {
      const cellId = accountId ? null : await controlCell();
      const r = await relay.post<DoDraft>(
        "/admin/assistant/draft",
        { request, ...(accountId ? { account_id: accountId } : {}), thread_id: thread, ...(previous ? { previous } : {}) },
        { accountId, employeeId, ...(cellId ? { cellId } : {}) },
      );
      doDispatch({ type: "drafted", id, draft: draftFrom(r, accountId) });
    } catch (e) {
      const detail = e instanceof Error && e.message ? ` (${e.message})` : "";
      doDispatch({ type: "fail", id, msg: `Couldn't reach the assistant${detail} — try again in a moment.` });
    }
  }, [accountId, employeeId, doRun]);
  const doFromQuestion = useCallback((question: string) => {
    doDispatch({ type: "enter" });
    void sendDo(question);
  }, [sendDo]);
  const startRun = useCallback((type: "start" | "skipAnimation") => {
    doDispatch({ type });
    if (!open) dispatch({ type: "toggle" });
  }, [open]);
  const { theme, setTheme } = useTheme();
  const appliedSettings = useAppliedSettings().data;
  const flags = useFlags();
  const chatterOnly = isChatterOnly(user, chatter);
  const isMaster = user?.is_admin === true;
  const prepassUi = useLazyModule(prepassMod, open || pathname === HELP_PATH);
  const filterOf = useCallback((p: Prepass) => ({
    chatterOnly, grantedPages: p.sessionGrantedPages(chatterOnly, appliedSettings?.permissions), master: isMaster, flags,
  }), [chatterOnly, appliedSettings?.permissions, flags, isMaster]);
  const navFilter = useMemo(() => (prepassUi ? filterOf(prepassUi) : null), [prepassUi, filterOf]);
  const commandTargets = useMemo(() => (prepassUi && navFilter ? prepassUi.commandLinks(navFilter) : EMPTY_TARGETS), [prepassUi, navFilter]);
  const openPages = useMemo(() => (prepassUi && navFilter ? prepassUi.openablePages(navFilter) : EMPTY_PAGES), [prepassUi, navFilter]);
  const command = useCallback(async (question: string): Promise<PrepassHit | null> => {
    const p = prepassUi ?? await prepassMod.preload().catch(() => undefined);
    if (!p) return null;
    const hit = p.prepass(question, p === prepassUi ? commandTargets : p.commandLinks(filterOf(p)));
    if (!hit) return null;
    doDispatch({ type: "exit" });
    const id = nextId.current++;
    const focus = accountId ?? null;
    dispatch({ type: "asked", id, question, ts: new Date().toISOString(), thread: active ?? newThreadId(), accountId: focus });
    // A command is a confirmation line, never a server turn (rowId null), so nothing of it reaches the model's history.
    const done = (answer: string) => dispatch({ type: "settled", id, answer, error: null, rowId: null });
    if (hit.kind === "navigate") {
      router.push(hit.href);
      done(p.confirmation(hit));
    } else if (hit.kind === "theme") {
      const next = hit.theme === "toggle" ? (theme === "dark" ? "light" : "dark") : hit.theme;
      setTheme(next);
      done(p.confirmation(hit, next));
    } else if (!focus) {
      done(`Pick a model first — @${hit.handle}'s chat belongs to one model.`);
    } else {
      relay.get<{ id?: number | string | null }>(`/api/of/v2/users/${encodeURIComponent(hit.handle)}`, { accountId: focus, employeeId })
        .then((u) => {
          if (u?.id == null || u.id === "") throw new Error("no such fan");
          router.push(fanDeepLinkHref(focus, u.id));
          done(p.confirmation(hit));
        })
        .catch(() => done(`Couldn't find @${hit.handle} on this model.`));
    }
    return hit;
  }, [prepassUi, commandTargets, filterOf, accountId, active, router, theme, setTheme, employeeId]);

  const doCallbacks = useMemo<DoCallbacks>(() => ({
    start: () => startRun("start"),
    skipAnimation: () => startRun("skipAnimation"),
    cancel: () => doDispatch({ type: "reset" }),
    stop: () => doDispatch({ type: "abort", reason: "Stopped" }),
    askAsQuestion: (request: string) => { doDispatch({ type: "exit" }); void ask(request, true); },
  }), [startRun, ask]);

  const pick = useCallback((focus: Focus) => dispatch({ type: "pick", focus }), []);
  const newChat = useCallback(() => dispatch({ type: "new_chat" }), []);
  const openThread = useCallback(
    (t: ThreadSummary) => dispatch({ type: "open_thread", thread: t.id, focus: t.focus }), []);

  const shown = useMemo(() => turnsOf(active, history, turns), [active, history, turns]);
  const threads = useMemo(() => threadsOf(history, turns), [history, turns]);
  const rosterIds = state.roster.ids;
  const accounts = useMemo(() => {
    if (rosterIds === null) return NO_ACCOUNTS;
    const meta = new Map((owned ?? []).map((a) => [a.id, a]));
    return rosterIds.flatMap((id) => meta.get(id) ?? []);
  }, [rosterIds, owned]);
  const value: AssistantState = {
    hydrated, open, unread, active, held, toggle, ask, command, accountId,
    accounts, rosterLoaded: rosterIds !== null, isUser: state.roster.isUser, canChat: prepassUi ? prepassUi.canOpenChats(commandTargets) : false, openPages,
    canGeneral: canGeneralOf(state.roster),
    appFocus: appFocusOf(state),
    shown, threads,
    pick, newChat, openThread, userName,
    doOffer, doRun, enterDo, exitDo, sendDo, doFromQuestion, doCallbacks,
    support, principal, markSupportRead,
  };
  useLayoutEffect(() => {
    slot?.publish(value);
  });
  useEffect(() => () => slot?.publish(null), [slot]);
  const inner = externalBridge ? children : <AgentBridgeProvider bridge={bridge}>{children}</AgentBridgeProvider>;
  return (
    <AssistantSlotContext.Provider value={null}>
      <AssistantContext.Provider value={value}>
        {inner}
        {doRun.phase !== "off" && runnerMod && (
          <runnerMod.DoRunnerHost
            run={doRun}
            dispatch={doDispatch}
            bridge={bridge}
            navigate={navigate}
            employeeId={employeeId}
          />
        )}
      </AssistantContext.Provider>
    </AssistantSlotContext.Provider>
  );
}

export function useOptionalAssistant(): AssistantState | null {
  const direct = useContext(AssistantContext);
  const slotted = useAssistantSlotValue();
  return direct ?? slotted;
}

export function useAssistant(): AssistantState {
  const v = useOptionalAssistant();
  if (!v) throw new Error("useAssistant needs an <AssistantProvider> above it");
  return v;
}

const assistantWidget = lazyModule(() => import("./AssistantWidget"));

export function AssistantLauncher() {
  const shown = !isPopoutRoute(usePathname() ?? "/");
  const Widget = useLazyModule(assistantWidget, shown)?.AssistantWidget;
  return shown && Widget ? <Widget /> : null;
}

export function AssistantRuntime({ bridge, slot }: { bridge: AgentBridge; slot: AssistantSlot }) {
  return (
    <AssistantProvider bridge={bridge} slot={slot}>
      <AssistantLauncher />
    </AssistantProvider>
  );
}
