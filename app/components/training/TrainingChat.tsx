"use client";


import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from "react";

import { InflowwPalette } from "@/components/chat/InflowwPalette";
import { MessageList } from "@/components/chat/MessageList";
import { BELOW_LG } from "@/hooks/useIsDesktop";
import { useMediaQuery } from "@/hooks/useMediaQuery";
import { MP } from "@/lib/messagesPro";
import { useTrainingActions, useTrainingCatalog, useTrainingSession, type SendBody } from "@/lib/training";
import { cn } from "@/lib/utils";
import { DemoBanner, DemoLimit, DEMO_FAN } from "./DemoBanner";
import { LiveFanBox } from "./inbox/LiveFanBox";
import { ShiftClock } from "./StandOut";
import { LiveMeter } from "./inbox/LiveMeter";
import { CREATOR_ID, difficultyLabel, latestNotice, toOfMessages } from "./inbox/adapt";
import { PpvSheet } from "./inbox/PpvSheet";
import { PracticeComposer } from "./inbox/PracticeComposer";
import { PracticeHeader } from "./inbox/PracticeHeader";
import { PracticeInsights } from "./inbox/PracticeInsights";
import { PracticeList } from "./inbox/PracticeList";
import { INITIAL_PANE, phonePanes, practicePaneReducer } from "./practicePane";
import { tutorialEvent } from "./Tutorial";
import {
  buildPayload, buildPickerPayload, debounceReady, DEBOUNCE_MS, INITIAL_CHAT, trainingChatReducer,
} from "./trainingChatState";

const noop = () => {};
const HIDE_HELP_BUBBLE = "[data-assistant-ui]{display:none!important}";
const errText = (e: unknown, fallback: string) => (e instanceof Error && e.message ? e.message : fallback);

export default function TrainingChat({ sessionId, applicant = false }: { sessionId: string; applicant?: boolean }) {
  const router = useRouter();
  const sessionQ = useTrainingSession(sessionId);
  const catalog = useTrainingCatalog().data;
  const { send, fanTurn, skipWait, end, hint } = useTrainingActions(sessionId);
  const [hintText, setHintText] = useState<string | null>(null);
  const [state, dispatch] = useReducer(trainingChatReducer, INITIAL_CHAT);
  const [highlight, setHighlight] = useState<string | null>(null);
  const [pane, paneDispatch] = useReducer(practicePaneReducer, INITIAL_PANE);
  const narrow = useMediaQuery(BELOW_LG);

  const session = sessionQ.data;
  const watching = session?.mine === false;
  const trainer = !!catalog && catalog.me.role !== "trainee";
  const full = !!catalog && !catalog.demo?.on;
  const open = !!session && session.status !== "scored" && session.status !== "ended";
  const scoringNow = session?.status === "scoring" || session?.status === "ending";
  const scoringStalled = scoringNow && !!session?.scoring_stalled;
  const scored = session?.status === "scored" && !!session.score;
  const demo = catalog?.demo?.on ? catalog.demo : null;
  const cap = demo?.msg_cap ?? null;
  const msgsLeft = cap === null ? undefined : Math.max(0, cap - (session?.messages ?? []).filter((m) => m.side === "trainee").length);
  const capped = msgsLeft === 0;

  useEffect(() => {
    if (scored) { paneDispatch({ type: "show", tab: "score" }); if (!applicant) tutorialEvent("scored"); }
  }, [scored, applicant]);

  const fanCount = (session?.messages ?? []).filter((m) => m.side === "fan").length;
  const lastFanCount = useRef<number | null>(null);
  useEffect(() => {
    if (lastFanCount.current !== null && fanCount > lastFanCount.current && !applicant) tutorialEvent("fan-replied");
    lastFanCount.current = fanCount;
  }, [fanCount, applicant]);

  const slash = state.draft.startsWith("/");
  useEffect(() => {
    if (slash && open && !applicant) paneDispatch({ type: "show", tab: "scripts", phone: narrow });
  }, [slash, open, applicant, narrow]);

  const ready = debounceReady(state);
  const fireFanTurn = fanTurn.mutateAsync;
  const runFanTurn = useCallback(async () => {
    dispatch({ type: "fanTurnFired" });
    try {
      await fireFanTurn();
      return true;
    } catch (e) {
      dispatch({ type: "fanTurnFailed", error: errText(e, "The fan’s reply didn’t start.") });
      return false;
    }
  }, [fireFanTurn]);
  useEffect(() => {
    if (!ready) return;
    const t = setTimeout(() => { void runFanTurn(); }, DEBOUNCE_MS);
    return () => clearTimeout(t);
  }, [ready, state.seq, runFanTurn]);

  const persona = catalog?.persona.name ?? "Mia";
  const fan = session?.fan_name || "Fan";
  const ofMessages = useMemo(
    () => (session ? toOfMessages(session.messages, catalog?.vault ?? [], persona, fan) : []),
    [session, catalog?.vault, persona, fan],
  );

  const post = (body: SendBody | null, from: "draft" | "picker" | "script") => {
    if (!body || !open || scoringNow || capped) return;
    dispatch({ type: "submit", from });
    send.mutateAsync(body).then(
      () => { dispatch({ type: "sent", from }); if (!applicant) tutorialEvent(from === "picker" ? "ppv-sent" : "sent"); },
      (e) => dispatch({ type: "sendFailed", error: errText(e, "The message wasn’t sent."), draft: from === "draft" ? body.text : undefined }),
    );
  };

  const postSequence = async (bodies: SendBody[]) => {
    if (!open || scoringNow || capped) return;
    for (const body of bodies) {
      dispatch({ type: "submit", from: "script" });
      try {
        await send.mutateAsync(body);
        dispatch({ type: "sent" });
      } catch (e) {
        dispatch({ type: "sendFailed", error: errText(e, "The message wasn’t sent.") });
        return;
      }
    }
  };

  const onSkip = async () => {
    if (state.armed && !(await runFanTurn())) return;
    skipWait.mutate();
  };

  const option = (kind: "scenario" | "fan_type", id: string) =>
    (kind === "scenario" ? catalog?.scenarios : catalog?.fan_types)?.find((x) => x.id === id);

  if (sessionQ.isLoading || !session) {
    return (
      <InflowwPalette className={cn(MP.panes.root, "h-chat grid place-items-center text-fg-dim")}>
        {sessionQ.isLoading ? <span role="status">Loading chat…</span> : (
          <div className="flex flex-col items-center gap-3">
            <p role="alert" className="text-err">{sessionQ.error?.message || "This practice chat can’t be found."}</p>
            {!applicant && <a href="/training" className="text-[var(--inf-accent-text,var(--color-accent))] hover:underline">Back to Training</a>}
          </div>
        )}
      </InflowwPalette>
    );
  }

  const waiting = session.fan_pending || fanTurn.isPending;
  const left = !!session.fan_left;
  const canSkip = !(state.inFlight > 0 || skipWait.isPending || (!state.armed && !waiting));
  const scenario = session.scenario_label ?? option("scenario", session.scenario)?.label ?? session.scenario;
  const fanType = session.fan_label ?? option("fan_type", session.fan_type)?.label ?? session.fan_type;
  const difficulty = difficultyLabel(catalog?.presets, session.difficulty ?? {});
  const facts = [scenario, fanType, difficulty, ...(!demo && session.writer === "template" ? ["template writer"] : []),
    ...(session.live_fan && !session.plays_fan ? [`Live with ${session.live_fan}`] : [])];
  const presence = left ? { online: false, text: "Left the chat" }
    : open ? { online: true, text: "Available now" } : { online: false, text: "Chat ended" };
  const notice = left && open ? `${fan} left the chat. ${applicant ? "Finish the test" : "End and score it"} when you’re ready.` : latestNotice(session.messages);
  const phone = phonePanes(pane);

  return (
    <InflowwPalette className={cn(MP.panes.root, "h-chat flex flex-col overflow-hidden")}>
      <style>{HIDE_HELP_BUBBLE}</style>
      {demo && <DemoBanner compact cap={cap} left={open ? msgsLeft : undefined} />}
      {scored && (
        <div role="tablist" aria-label="Show on phone" className="lg:hidden flex shrink-0 border-b border-[var(--inf-rule,var(--color-border))]">
          {(["chat", "report"] as const).map((v) => (
            <button key={v} type="button" role="tab" aria-selected={phone.panel === (v === "report")}
              onClick={() => paneDispatch({ type: "phone", view: v })}
              className={cn(MP.ours.TrainingChat.phoneTab, "flex-1", phone.panel === (v === "report")
                ? cn(MP.ours.TrainingChat.phoneTabOn, "text-[var(--inf-accent-text,var(--color-accent))] border-current") : "text-fg-dim")}>
              {v === "chat" ? "Chat" : "Report"}
            </button>
          ))}
        </div>
      )}
      <div className="flex-1 min-h-0 lg:flex">
        {!applicant && (
          <div data-mp-pane="fan-list" className={cn(MP.panes.fanList, "hidden lg:block min-h-0 h-full border-[var(--inf-rule,var(--color-border))]")}>
            <PracticeList currentId={sessionId} fanLabel={(id) => option("fan_type", id)?.label ?? id}
              onOpen={(id) => router.push(`/training?session=${encodeURIComponent(id)}`)} />
          </div>
        )}
        <section aria-label="Transcript" className={cn("@container flex-1 min-w-0 h-full flex-col", phone.transcript ? "flex" : "hidden lg:flex", "bg-[var(--inf-thread,var(--color-bg))]")}>
          {watching && full && (
            <p role="status" className={cn(MP.ours.TrainingChat.watchBar, "flex items-center border-[var(--inf-rule,var(--color-border))] bg-[var(--inf-card,var(--color-bg-elev-1))]")}>
              <span aria-hidden className={cn("size-2 rounded-full", open ? "bg-[var(--inf-presence-online,var(--color-ok))] animate-pulse" : "bg-fg-dim")} />
              {session.plays_fan
                ? <span>Live Chat: you are <strong>{fan}</strong>, chatting with <strong>{session.trainee}</strong>{open ? " · their messages appear within a few seconds" : " · this chat is finished"}</span>
                : <span>Watching <strong>{session.trainee}</strong>{open ? " live · new messages appear within a few seconds" : " · this chat is finished"}</span>}
            </p>
          )}
          <PracticeHeader demo={demo ? DEMO_FAN : undefined} fan={fan} presence={presence} typing={waiting && open} facts={facts} open={open && !watching} watchingLive={watching && open}
            canSkip={canSkip && !scoringNow} scoring={end.isPending || (scoringNow && !scoringStalled)} applicant={applicant} endDisabled={end.isPending || (scoringNow && !scoringStalled) || state.inFlight > 0}
            insightsOpen={pane.open} onSkip={onSkip}
            onEnd={() => { dispatch({ type: "fanTurnFired" }); end.mutate(); }}
            onToggleInsights={() => paneDispatch({ type: "toggle", phone: narrow })} />
          {end.error && <p role="alert" className="px-5 py-2 text-xs text-err border-b border-border">{end.error.message}</p>}
          {full && session.shift && <ShiftClock session={session} onFinish={applicant ? () => { dispatch({ type: "fanTurnFired" }); end.mutate(); } : undefined} />}
          {full && session.meter && <LiveMeter meter={session.meter} trainer={trainer} />}
          {full && !session.meter && session.meter_hidden && (
            <p className={cn(MP.ours.TrainingChat.meterOff, "border-[var(--inf-rule,var(--color-border))] text-fg-dim")}>
              Mood meter off for this drill: read him yourself.
            </p>
          )}
          <MessageList
            messages={ofMessages} ownerUserId={CREATOR_ID} accountId={null} fanId={null}
            isLoading={false} isError={false} hasOlder={false} loadingOlder={false} headSettled
            onLoadOlder={noop} onRetry={noop} highlightId={highlight}
          />
          {open && session.plays_fan && <LiveFanBox sessionId={sessionId} session={session} fan={fan} />}
          {open && (!watching || (trainer && scoringStalled)) && scoringNow && (
            <p role="status" className="flex shrink-0 items-center gap-3 border-t border-[var(--inf-rule,var(--color-border))] px-5 py-4 text-sm text-fg-dim">
              <span>{scoringStalled ? "Scoring timed out." : "Scoring, please wait…"}</span>
              {scoringStalled && (
                <button type="button" onClick={() => end.mutate()} disabled={end.isPending}
                  className="font-medium text-[var(--inf-accent-text,var(--color-accent))] hover:underline disabled:opacity-50">
                  Retry scoring
                </button>
              )}
            </p>
          )}
          {open && !watching && !scoringNow && capped && cap !== null && <DemoLimit cap={cap} />}
          {open && !watching && !scoringNow && state.turnError && (
            <p role="alert" className="flex shrink-0 items-center gap-3 border-t border-[var(--inf-rule,var(--color-border))] px-5 py-2 text-xs text-err">
              <span className="flex-1 min-w-0">{state.turnError}</span>
              <button type="button" onClick={() => void runFanTurn()} disabled={fanTurn.isPending} aria-label="Retry the fan's reply"
                className="shrink-0 font-medium text-[var(--inf-accent-text,var(--color-accent))] hover:underline disabled:opacity-50">Retry</button>
            </p>
          )}
          {open && !watching && !scoringNow && !capped && (
            <PracticeComposer state={state} dispatch={dispatch} onSend={() => post(buildPayload(state), "draft")}
              scriptsOpen={pane.open && pane.tab === "scripts"} onScripts={applicant ? undefined : () => paneDispatch({ type: "toggleScripts", phone: narrow })} notice={notice}
              hint={hintText ?? (hint.error ? hint.error.message : null)} hinting={hint.isPending}
              onHint={full && !session.hiring ? () => hint.mutate(undefined, { onSuccess: (r) => setHintText(r.hint) }) : undefined}
              onCloseHint={() => { setHintText(null); hint.reset(); }} />
          )}
        </section>
        {pane.open && (
          <PracticeInsights tab={pane.tab} setTab={(t) => paneDispatch({ type: "tab", tab: t })} onClose={() => { paneDispatch({ type: "close" }); if (narrow && slash) dispatch({ type: "edit", text: "" }); }}
            phoneVisible={phone.panel}
            onScriptQuery={narrow ? (q) => dispatch({ type: "edit", text: `/${q}` }) : undefined}
            facts={{
              fan, fanType, fanBlurb: option("fan_type", session.fan_type)?.blurb, scenario, goal: session.goal ?? option("scenario", session.scenario)?.blurb,
              difficulty, persona: catalog?.persona ?? { name: persona, bio: "" },
            }}
            messages={session.messages} catalog={catalog} score={session.score} scored={scored}
            scriptQuery={slash ? state.draft.slice(1) : ""}
            onLine={(b) => { post(b, "script"); if (slash) dispatch({ type: "edit", text: "" }); }}
            onCard={(prefill) => { dispatch({ type: "openPicker", prefill }); if (slash) dispatch({ type: "edit", text: "" }); }}
            onSequence={watching ? undefined : (bodies) => { void postSequence(bodies); if (slash) dispatch({ type: "edit", text: "" }); }}
            onJump={(ids) => { setHighlight(ids.length ? String(ids[0]) : null); paneDispatch({ type: "jump" }); }}
            notesFor={trainer && full ? sessionId : undefined} watching={watching} noScripts={applicant}
            showMood={trainer && full && (watching || scored)} hintsUsed={full ? session.hints_used : undefined} />
        )}
      </div>
      {state.picker && catalog && (
        <PpvSheet state={state} dispatch={dispatch} catalog={catalog}
          onSend={() => post(buildPickerPayload(state.picker), "picker")} />
      )}
    </InflowwPalette>
  );
}
