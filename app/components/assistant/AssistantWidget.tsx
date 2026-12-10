"use client";


import { useEffect, useMemo, useReducer, useRef, useState } from "react";
import { usePathname } from "next/navigation";
import { ArrowUp, ChevronDown, ChevronLeft, ChevronRight, History, LifeBuoy, MousePointerClick, X } from "lucide-react";

import { IfMark } from "@/components/auth/SiteLook";

import { useMediaQuery } from "@/hooks/useMediaQuery";
import { useDragPress } from "@/components/useDragPress";
import { cn } from "@/lib/utils";
import { lazyModule, useLazyModule } from "@/lib/lazyModule";
import { isPopoutRoute } from "@/lib/nav";
import { BRAND_NAME } from "@/lib/brand";
import { cardFocus, type Focus, type Turn } from "./assistantReducer";
import { HELP_PATH, useAssistant } from "./AssistantProvider";
import { useBodyScrollLock } from "./useBodyScrollLock";
import { CARD, DoPill, DoThread, pillFor } from "./DoMode";
import { flowForHref } from "./doFlows";
import { type DoRun } from "./doRunReducer";
import { FocusLine } from "./FocusLine";
import { ThreadList } from "./ThreadList";
import { SupportButton, SupportPanel } from "./SupportPanel";
import { initialSupportEntry, supportEntryReducer } from "./supportReducer";
import { UltraPanel, UltraToggle, useUltraMode } from "@/components/ultra/UltraPanel";
import {
  DESK_CLEARANCE, DESK_OFFSET, TAB_WIDTH, initialLauncherState, launcherClearance, launcherDockReducer, launcherSpot, parseLauncherDock,
  type Clearance,
} from "./launcherDockReducer";

export type { Turn } from "./assistantReducer";

export const LAUNCHER_KEY = "chatterly:assistant_launcher_v2";

// Mirrors MAX_QUESTION_CHARS in service/assistant_api.py: past it pydantic 422s, the one failure the 200-always contract doesn't cover.
const MAX_QUESTION_CHARS = 1000;

const NO_ACCOUNT_HINT =
  "No account connected yet — answers come from the manual. To connect one: Creators → Manage creators → Add creator.";
const NO_ACCOUNT_CHATTER = "No creator assigned to you yet — ask your agency to share one, then ask here.";


function useClearance(c: Clearance | null) {
  const bottom = c?.bottom;
  const right = c?.right;
  useEffect(() => {
    if (bottom == null || right == null) return;
    const root = document.documentElement.style;
    root.setProperty("--assistant-clear-bottom", `${bottom}px`);
    root.setProperty("--assistant-clear-right", `${right}px`);
    return () => {
      root.removeProperty("--assistant-clear-bottom");
      root.removeProperty("--assistant-clear-right");
    };
  }, [bottom, right]);
}

export function AssistantWidget() {
  const a = useAssistant();
  const pathname = usePathname();
  const onMessagesPro = isPopoutRoute(pathname ?? "/");
  const phone = useMediaQuery("(max-width: 767.98px)");
  const [expanded, setExpanded] = useState<DoRun | null>(null);
  const unread = a.unread || a.support.unread > 0;
  const shown = a.hydrated && pathname !== HELP_PATH && !onMessagesPro;
  useClearance(shown && !phone ? DESK_CLEARANCE : null);

  if (!shown) return null;

  if (phone) {
    return (
      <>
        {a.open && (pillFor(a.doRun, expanded)
          ? <DoPill run={a.doRun} onStop={a.doCallbacks.stop} onOpen={() => setExpanded(a.doRun)} />
          : <AssistantPanel variant="sheet" onClose={a.toggle} />)}
        <PhoneLauncher hidden={a.open} unread={unread} onOpen={a.toggle} />
      </>
    );
  }

  return (
    <>
      {a.open && <AssistantPanel variant="dock" onClose={a.toggle} />}
      <button
        type="button"
        data-assistant-ui
        onClick={a.toggle}
        style={{ bottom: DESK_OFFSET, right: DESK_OFFSET }}
        className={cn(
          "fixed z-40 grid place-items-center",
          "h-12 w-12 rounded-full bg-black text-white",
          "shadow-[0_4px_16px_rgba(0,0,0,0.35)] transition-transform hover:scale-105",
        )}
        title={a.open ? "Close help" : "Ask for help with this product"}
        aria-expanded={a.open}
        aria-label="Help assistant"
      >
        {a.open ? <ChevronDown className="h-6 w-6" aria-hidden /> : <LauncherIcon />}
        {unread && !a.open && (
          <span
            className="absolute right-0 top-0 h-3 w-3 rounded-full bg-[#e5372f]"
            aria-label="New reply"
          />
        )}
      </button>
    </>
  );
}

function PhoneLauncher({ hidden, unread, onOpen }: { hidden: boolean; unread: boolean; onOpen: () => void }) {
  const [s, dispatch] = useReducer(launcherDockReducer, initialLauncherState);

  useEffect(() => {
    let raw: string | null = null;
    try { raw = window.localStorage.getItem(LAUNCHER_KEY); } catch { }
    dispatch({ type: "load", dock: parseLauncherDock(raw), vw: window.innerWidth, vh: window.innerHeight });
    const onResize = () => dispatch({ type: "resize", vw: window.innerWidth, vh: window.innerHeight });
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);

  useEffect(() => {
    if (s.saves === 0) return;
    try { window.localStorage.setItem(LAUNCHER_KEY, JSON.stringify(s.dock)); } catch {}
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [s.saves]);

  const { onPointerDown, swallowClick } = useDragPress({
    begin: (e) => {
      const r = e.currentTarget.getBoundingClientRect();
      return { x: r.left, y: r.top };
    },
    move: (o, dx, dy) => dispatch({ type: "dragMove", x: o.x + dx, y: o.y + dy }),
    drop: () => dispatch({ type: "drop" }),
  });

  useClearance(s.loaded && !hidden ? launcherClearance(s) : null);

  if (!s.loaded || hidden) return null;
  const { left, top } = launcherSpot(s);
  const dot = unread && (
    <span className="absolute right-0 top-0 h-3 w-3 rounded-full bg-[#e5372f]" aria-label="New reply" />
  );

  if (s.dock.tucked) {
    const onLeft = s.dock.edge === "left";
    return (
      <button
        key="tab"
        type="button"
        onClick={() => { if (!swallowClick()) dispatch({ type: "untuck" }); }}
        style={{ top, width: TAB_WIDTH }}
        className={cn(
          "fixed z-40 grid h-12 place-items-center bg-black text-white",
          "shadow-[0_4px_16px_rgba(0,0,0,0.35)]",
          onLeft ? "left-0 rounded-r-xl" : "right-0 rounded-l-xl",
        )}
        title="Show help"
        aria-label="Show help assistant"
      >
        {onLeft ? <ChevronRight className="h-5 w-5" aria-hidden /> : <ChevronLeft className="h-5 w-5" aria-hidden />}
        {dot}
      </button>
    );
  }

  return (
    <button
      key="icon"
      type="button"
      onPointerDown={onPointerDown}
      // swallowClick: the release that tucked the icon must not land here and pull it straight back out.
      onClick={() => { if (!swallowClick()) onOpen(); }}
      style={{ left, top }}
      className={cn(
        "fixed z-40 grid h-12 w-12 touch-none select-none place-items-center rounded-full bg-black text-white",
        "shadow-[0_4px_16px_rgba(0,0,0,0.35)]",
        !s.drag && "transition-[left,top] duration-200 ease-out",
      )}
      title="Ask for help with this product (drag to move, push past the edge to tuck away)"
      aria-label="Help assistant"
      data-edge={s.drag ? "dragging" : s.dock.edge}
    >
      <LauncherIcon />
      {dot}
    </button>
  );
}

function LauncherIcon() {
  return (
    <svg viewBox="0 0 28 30" className="h-6 w-6" aria-hidden>
      <path d="M5 1h18a5 5 0 0 1 5 5v23l-6.5-4H5a5 5 0 0 1-5-5V6a5 5 0 0 1 5-5z" fill="currentColor" />
      <path d="M7.5 14.5c3.6 3.2 9.4 3.2 13 0" fill="none" stroke="black" strokeWidth="2" strokeLinecap="round" />
    </svg>
  );
}


const answerText = lazyModule(() => import("./AnswerText"));

const VARIANT = {
  dock: {
    frame: cn(
      "fixed bottom-[84px] right-5 z-40",
      "w-[400px] h-[min(704px,calc(100dvh-104px))] rounded-2xl",
      "shadow-[0_8px_40px_rgba(0,0,0,0.35)]",
    ),
    column: "",
    composerPad: "",
    inputText: "text-[14px]",
    closeOnNavigate: false,
    lockPage: false,
  },
  page: {
    frame: "relative h-chat min-h-0 w-full",
    column: "mx-auto w-full max-w-[720px]",
    composerPad: "",
    inputText: "text-[14px]",
    closeOnNavigate: false,
    lockPage: false,
  },
  sheet: {
    frame: "fixed inset-x-0 top-[var(--vvt,0px)] z-50 h-[var(--vvh,100dvh)] w-full",
    column: "",
    composerPad: "pb-[max(1rem,env(safe-area-inset-bottom))]",
    // 16px: iOS zooms the page into any smaller input.
    inputText: "text-[16px]",
    closeOnNavigate: true,
    lockPage: true,
  },
} as const;

export function AssistantPanel(props: AssistantPanelProps) {
  const { principal } = useAssistant();
  return <AssistantPanelContent key={principal} {...props} />;
}

interface AssistantPanelProps {
  variant: "dock" | "page" | "sheet";
  onClose?: () => void;
}

function AssistantPanelContent({
  variant,
  onClose,
}: AssistantPanelProps) {
  const {
    shown, threads, active, held, userName, accounts, rosterLoaded, isUser, accountId, canGeneral, appFocus, canChat, openPages,
    ask, command, pick, newChat, openThread,
    doOffer, doRun, enterDo, exitDo, sendDo, doFromQuestion, doCallbacks, support, markSupportRead,
  } = useAssistant();
  const answer = useLazyModule(answerText);
  const [ultra, setUltra] = useUltraMode(isUser);
  const [draft, setDraft] = useState("");
  const [listOpen, setListOpen] = useState(false);
  const [supportEntry, supportTo] = useReducer(supportEntryReducer, initialSupportEntry);
  const listRef = useRef<HTMLDivElement | null>(null);
  const composerRef = useRef<HTMLTextAreaElement | null>(null);
  const doOn = doRun.phase !== "off";
  const doBusy = doRun.phase === "drafting" || doRun.phase === "running";
  const canSend = draft.trim().length > 0 && accountId !== undefined && !(doOn && doBusy);
  const empty = shown.length === 0 && !doOn;
  const v = VARIANT[variant];
  useBodyScrollLock(v.lockPage);
  const leave = v.closeOnNavigate ? onClose : undefined;
  const column = v.column;
  const accountIds = useMemo(() => (rosterLoaded ? accounts.map((a) => a.id) : null), [accounts, rosterLoaded]);
  const text = (body: string, muted = false, focus: Focus = null) => answer
    ? <answer.AnswerText text={body} muted={muted} onNavigate={leave} focus={focus} accountIds={accountIds} canChat={canChat} pages={openPages} />
    : <span className="whitespace-pre-wrap">{body}</span>;

  useEffect(() => {
    const el = listRef.current;
    // Scroll the list box, not a sentinel: scrollIntoView walks up to the nearest scrollable ancestor, which on a short page is the document.
    if (el) el.scrollTop = el.scrollHeight;
  }, [shown]);

  const supportButton = support.configured
    ? <SupportButton unread={support.unread > 0} onClick={() => supportTo({ type: "open" })} />
    : null;

  if (supportEntry.open && support.configured) {
    return (
      <SupportPanel frame={v.frame} column={column} composerPad={v.composerPad} inputText={v.inputText}
        unread={support.unread} draft={supportEntry.draft} onEntry={supportTo}
        onBack={() => supportTo({ type: "close" })} onClose={onClose} onRead={markSupportRead} />
    );
  }

  if (ultra) {
    return (
      <UltraPanel frame={v.frame} column={column} composerPad={v.composerPad} inputText={v.inputText}
        onClose={onClose} onOff={() => setUltra(false)} headerAction={supportButton} />
    );
  }

  const send = () => {
    if (!canSend) return;
    const q = draft.trim().slice(0, MAX_QUESTION_CHARS);
    const hit = command(q);
    if (hit) {
      if (hit.kind !== "theme") leave?.();
    } else if (doOn) sendDo(q);
    else ask(q);
    setDraft("");
  };
  const offersDo = (body: string) => !!answer && answer.findPaths(body, openPages).some((h) => flowForHref(h.href) !== null);

  const lastTurnId = shown.length > 0 ? shown[shown.length - 1].id : null;
  const renderTurn = (t: Turn) => (
    <div key={t.id} className="flex flex-col gap-2">
      <div className="self-end max-w-[85%] rounded-2xl rounded-br-md bg-fg text-panel px-3.5 py-2 text-[13px] whitespace-pre-wrap break-words">
        {t.question}
      </div>
      {t.answer === null ? (
        <div className="self-start rounded-2xl rounded-bl-md bg-bg-elev-1 px-3.5 py-2 text-[13px] text-fg-dim animate-pulse">
          thinking…
        </div>
      ) : (
        <div
          className={cn(
            "self-start max-w-[92%] rounded-2xl rounded-bl-md bg-bg-elev-1 px-3.5 py-2",
            "text-[13px] leading-relaxed break-words",
            t.error ? "text-fg-dim" : "text-fg",
          )}
        >
          {text(t.answer, !!t.error, cardFocus(t))}
        </div>
      )}
      {doOffer.enabled && t.answer !== null && !t.error && !t.fromDo && offersDo(t.answer) && (
        <button
          type="button"
          onClick={() => doFromQuestion(t.question)}
          className="self-start flex h-8 items-center gap-1.5 rounded-full border border-border-light bg-panel px-3 text-[13px] font-medium text-fg hover:border-muted"
          title="Opens the page and fills it in for you — saved OFF"
        >
          <MousePointerClick className="h-4 w-4" aria-hidden />Do it for me
        </button>
      )}
      {support.configured && t.id === lastTurnId && t.answer !== null && (
        <button
          type="button"
          onClick={() => supportTo({ type: "contact", question: t.question })}
          className="self-start flex h-8 items-center gap-1.5 rounded-full border border-border-light bg-panel px-3 text-[13px] font-medium text-fg hover:border-muted"
          title="Message a real person on the team — your question is copied in, nothing is sent until you press send"
        >
          <LifeBuoy className="h-4 w-4" aria-hidden />Contact support
        </button>
      )}
    </div>
  );

  return (
    <div
      data-look={variant === "page" ? undefined : "messenger"}
      data-assistant-ui
      className={cn("flex flex-col bg-panel text-fg overflow-hidden", v.frame, variant === "dock" && doRun.phase === "running" && "z-[60]")}
    >
      <div
        className={cn(
          "shrink-0 pt-[37px] text-white",
          empty
            ? "pb-[120px] bg-[linear-gradient(180deg,#242424_0%,#2d2d2d_63%,#2d2d2d_72%,var(--color-panel)_100%)]"
            : "pb-10 bg-[linear-gradient(180deg,#242424_0%,#2d2d2d_55%,var(--color-panel)_100%)]",
        )}
      >
        <div className={cn("px-10", column)}>
          <div className="flex h-8 items-center gap-5">
            {(active !== null || doOn) && (
              <button
                type="button"
                onClick={doOn ? exitDo : newChat}
                disabled={doRun.phase === "running"}
                className="-ml-6 -mr-3 grid h-8 w-8 place-items-center rounded-md text-white hover:bg-white/10 disabled:opacity-40"
                title={doOn ? "Back — leave Do it for me" : "Back — start a new chat"}
                aria-label={doOn ? "Leave Do it for me" : "New chat"}
              >
                <ChevronLeft className="h-5 w-5" aria-hidden />
              </button>
            )}
            <IfMark className="size-7" />
            <span className="text-[18px] font-bold">{BRAND_NAME.toUpperCase()}</span>
            <span className="-mr-4 ml-auto flex items-center gap-1">
              {supportButton}
              {threads.length > 0 && (
                <button
                  type="button"
                  onClick={() => setListOpen(true)}
                  className="grid h-8 w-8 place-items-center rounded-md text-white hover:bg-white/10"
                  title="Earlier conversations"
                  aria-label="Earlier conversations"
                >
                  <History className="h-[18px] w-[18px]" aria-hidden />
                </button>
              )}
              {onClose && (
                <button
                  type="button"
                  onClick={onClose}
                  className="grid h-8 w-8 place-items-center rounded-md text-white hover:bg-white/10"
                  title="Close"
                  aria-label="Close help"
                >
                  <X className="h-5 w-5" aria-hidden />
                </button>
              )}
            </span>
          </div>
          {empty ? (
            <h2 className="mt-[70px] text-[30px] font-bold leading-[1.1] text-[#fafafa]">
              Hi {userName || "there"} <span aria-hidden>👋</span>
              <br />
              How can we help?
            </h2>
          ) : (
            <p className="mt-2 text-[12px] text-white/60">
              {doOn ? "Do it for me — opens the page and fills it in" : "Ask how something works, or paste a fan to ask why"}
            </p>
          )}
        </div>
      </div>

      <div ref={listRef} className={cn(empty ? "-mt-[91px]" : "-mt-6", "flex-1 min-h-0 overflow-y-auto overscroll-contain pb-3")}>
        <div className={cn("px-5 flex flex-col gap-3", column)}>
          {empty && (
            <>
              {doOffer.show && (
                <div className="flex flex-col gap-1.5">
                  <button
                    type="button"
                    disabled={!doOffer.enabled}
                    onClick={() => { enterDo(); composerRef.current?.focus({ preventScroll: true }); }}
                    className={cn(CARD, "flex items-center gap-4 text-left",
                      doOffer.enabled ? "hover:border-border-light" : "cursor-not-allowed opacity-60")}
                  >
                    <span className="min-w-0 flex-1">
                      <span className="block text-[15px] font-semibold text-fg">Do it for me</span>
                      <span className="block text-[15px] text-fg-dim">Opens the page and fills it in</span>
                    </span>
                    <MousePointerClick className="h-5 w-5 shrink-0 text-fg" aria-hidden />
                  </button>
                  {doOffer.hint && <div className="px-1 text-[13px] text-fg-dim" data-testid="do-hint">{text(doOffer.hint, true)}</div>}
                </div>
              )}
              {threads.length > 0 && (
                <button
                  type="button"
                  onClick={() => setListOpen(true)}
                  className={cn(CARD, "flex items-center gap-4 text-left hover:border-border-light")}
                >
                  <History className="h-[22px] w-[22px] shrink-0 text-fg" aria-hidden />
                  <span className="min-w-0 flex-1">
                    <span className="block text-[15px] font-semibold text-fg">Earlier conversations</span>
                    <span className="block text-[15px] text-fg-dim">
                      {threads.length} conversation{threads.length === 1 ? "" : "s"} · last {WHEN.format(new Date(threads[0].last))}
                    </span>
                  </span>
                  <ChevronRight className="h-5 w-5 shrink-0 text-fg" aria-hidden />
                </button>
              )}
            </>
          )}
          {doOn ? <DoThread run={doRun} on={doCallbacks} text={text} /> : shown.map(renderTurn)}
        </div>
      </div>

      <div className="shrink-0 border-t border-border bg-panel">
        <div className={cn("px-4 pt-2.5 pb-4 flex flex-col gap-2", v.composerPad, column)}>
          {accounts.length > 0 && accountId !== undefined ? (
            <FocusLine
              focus={accountId} accounts={accounts} canGeneral={canGeneral} started={active !== null}
              held={held} appFocus={appFocus} onPick={pick} onNewChat={newChat}
            />
          ) : rosterLoaded && accounts.length === 0 && (
            <div className="px-1 text-[11px] leading-4 text-muted">{isUser ? text(NO_ACCOUNT_HINT) : NO_ACCOUNT_CHATTER}</div>
          )}
          {doOn && isUser && accountId === null && accounts.length > 0 && (
            <div className="px-1 text-[11px] leading-4 text-muted">No model picked — I can export a report; pick a model above to set up its page.</div>
          )}
          <div className="flex items-end gap-2 rounded-3xl border border-border bg-panel py-1.5 pl-4 pr-1.5 focus-within:border-fg-dim">
            <textarea
              ref={composerRef}
              value={draft}
              onChange={(e) => setDraft(e.target.value.slice(0, MAX_QUESTION_CHARS))}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  send();
                }
              }}
              placeholder={doOn ? "What should I set up?" : "Ask a question…"}
              title={doOn
                ? "Describe what to set up; you get a plan to check before anything is filled in. Enter to send · Shift+Enter for a new line"
                : "Answers come from the product manual; 'not supported' is a real answer. Enter to send · Shift+Enter for a new line"}
              rows={1}
              className={cn(
                "flex-1 min-w-0 max-h-28 resize-none bg-transparent py-1.5 leading-5 text-fg placeholder:text-muted focus:outline-none [field-sizing:content]",
                v.inputText,
              )}
            />
            <button
              type="button"
              onClick={send}
              disabled={!canSend}
              className="grid h-8 w-8 shrink-0 place-items-center rounded-full bg-fg text-panel transition-opacity disabled:opacity-25"
              aria-label="Ask"
              title="Send"
            >
              <ArrowUp className="h-4 w-4" aria-hidden />
            </button>
          </div>
          {isUser && <UltraToggle checked={false} onChange={setUltra} className="self-end px-1 text-muted" />}
        </div>
      </div>

      {listOpen && (
        <ThreadList
          threads={threads}
          active={active}
          accounts={accounts}
          onPick={(t) => { openThread(t); setListOpen(false); }}
          onClose={() => setListOpen(false)}
        />
      )}
    </div>
  );
}

const WHEN = new Intl.DateTimeFormat("en-US", {
  month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
});
