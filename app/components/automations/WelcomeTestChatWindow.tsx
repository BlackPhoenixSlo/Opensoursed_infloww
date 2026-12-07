"use client";

import { useEffect, useReducer, useRef, type KeyboardEvent } from "react";

import {
  buildTurnPayload, canSend, endLine, factsLine, FAN_TEXT_MAX, initWelcomeTest, paceLine, pickLine, progressLine, settingsLine,
  welcomeTestReducer,
  type Bubble, type ClosingPpv, type TurnResponse,
} from "@/components/automations/welcomeTestChat";
import { PPV_BORDER, PPV_FILL, ppvPriceLabel } from "@/components/chat/PpvStatus";
import { MediaStrip } from "@/components/settings/MediaStrip";
import { IfButton, IfTextArea } from "@/components/ui/infloww";
import { MP } from "@/lib/messagesPro";
import { relay } from "@/lib/relay";
import type { VaultMedia } from "@/lib/relay";
import { cn } from "@/lib/utils";

const newChatId = () => `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 10)}`;
const message = (e: unknown) => (e instanceof Error && e.message) || "Request failed";
const G = MP.ours.WelcomeTestChatWindow;

export function WelcomeTestChat({ accountId, media, tuning = null, unsaved = false }: {
  accountId: string; media: VaultMedia[]; tuning?: Record<string, unknown> | null; unsaved?: boolean;
}) {
  const [state, dispatch] = useReducer(welcomeTestReducer, undefined, initWelcomeTest);
  const fired = useRef(0);
  const endRef = useRef<HTMLDivElement>(null);
  const tuningRef = useRef(tuning);
  useEffect(() => { tuningRef.current = tuning; }, [tuning]);

  useEffect(() => {
    if (!state.inFlight || fired.current === state.seq) return;
    fired.current = state.seq;
    const body = buildTurnPayload(state, accountId, tuningRef.current);
    if (!body) return;
    const { chat_id: chatId } = body;
    const seq = state.seq;
    relay.post<TurnResponse>("/admin/welcome-chatter/test/turn", body, { accountId })
      .then((result) => dispatch({ type: "result", chatId, seq, result }))
      .catch((e) => dispatch({ type: "failed", chatId, seq, error: message(e) }));
  }, [state, accountId]);

  useEffect(() => {
    endRef.current?.scrollIntoView?.({ block: "nearest" });
  }, [state.messages.length, state.inFlight, state.ended]);

  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      dispatch({ type: "send" });
    }
  };
  const started = state.chatId !== null;
  const progress = progressLine(state);
  const end = endLine(state);

  return (
    <section aria-label="Test chat" className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className={cn(G.meta, unsaved && tuning ? "text-warn" : "text-muted")}>
          You are the fan. {settingsLine(tuning, unsaved)}; nothing is sent to OnlyFans.
        </p>
        <IfButton variant={started ? undefined : "primary"} onClick={() => dispatch({ type: "start", chatId: newChatId() })}>
          {started ? "New chat" : "Start"}
        </IfButton>
      </div>
      {started && (
        <div className={cn(G.meta, "text-fg-dim")}>
          <span data-testid="facts">{factsLine(state.facts)}</span>
          {progress && <span className="text-muted"> · {progress}</span>}
        </div>
      )}
      <div className={cn(G.window, "border-border")}>
        {!started && <p className={cn(G.empty, "m-auto text-muted")}>Press Start: the AI opens the chat.</p>}
        {state.messages.map((b, i) => (
          <div key={i}>
            <ChatBubble bubble={b} />
            {state.turns[i] && (
              <p data-testid="pace" className={cn(G.meta, "text-right text-muted")}>{paceLine(state.turns[i])}</p>
            )}
          </div>
        ))}
        {state.inFlight && <Dots />}
        {state.ended?.ppv && <ClosingBubble ppv={state.ended.ppv} accountId={accountId} media={media} />}
        {state.ended?.ppv && (
          <p data-testid="close-pick" className={cn(G.meta, "text-right text-muted")}>{pickLine(state.ended.ppv)}</p>
        )}
        {end && <p role="status" className={cn(G.endLine, "text-muted")}>{end}</p>}
        {state.error && (
          <div className="flex items-center gap-2 text-xs text-err">
            <span role="alert">{state.error}</span>
            <IfButton onClick={() => dispatch({ type: "retry" })}>Retry</IfButton>
          </div>
        )}
        <div ref={endRef} />
      </div>
      {started && !state.ended && (
        <div className="flex items-end gap-2">
          <IfTextArea aria-label="Fan message" rows={2} placeholder="Type as the fan…" value={state.text}
            onChange={(e) => dispatch({ type: "edit", text: e.target.value })} onKeyDown={onKey} className="min-h-10"
            maxLength={FAN_TEXT_MAX} />
          <IfButton variant="primary" size="lg" disabled={!canSend(state)} onClick={() => dispatch({ type: "send" })}>Send</IfButton>
        </div>
      )}
    </section>
  );
}

function ChatBubble({ bubble }: { bubble: Bubble }) {
  const fan = bubble.dir === "in";
  return (
    <div className={cn("flex", fan ? "justify-start" : "justify-end")}>
      <div data-testid={fan ? "fan-bubble" : "ai-bubble"} className={cn(G.bubbleWidth, "whitespace-pre-wrap break-words",
        MP.messageList.bubble, fan ? MP.messageList.bubbleTailIn : MP.messageList.bubbleTailOut,
        fan ? "bg-[var(--inf-bubble-in,var(--color-bg-elev-1))] text-fg" : "bg-accent text-white")}>
        {bubble.text}
      </div>
    </div>
  );
}

function ClosingBubble({ ppv, accountId, media }: { ppv: ClosingPpv; accountId: string; media: VaultMedia[] }) {
  const strip = ppv.media_ids.map((id) => media.find((m) => m.id === id) ?? { id });
  return (
    <div className="flex justify-end">
      <div data-testid="ppv" className={cn("flex flex-col whitespace-pre-wrap break-words text-white", MP.messageList.ppv,
        PPV_BORDER, PPV_FILL)}>
        <span className={MP.messageList.ppvTitle}>{ppv.text}</span>
        <MediaStrip media={strip} accountId={accountId} />
        <div className={MP.messageList.paidTag}>{ppvPriceLabel(ppv.price_cents / 100)}</div>
      </div>
    </div>
  );
}

function Dots() {
  return (
    <div role="status" aria-label="typing" className="flex justify-end">
      <span className={cn(G.dots, "inline-flex bg-accent/20", MP.messageList.bubble)}>
        {[0, 1, 2].map((i) => (
          <span key={i} aria-hidden className="h-1.5 w-1.5 animate-bounce rounded-full bg-accent"
            style={{ animationDelay: `${i * 150}ms` }} />
        ))}
      </span>
    </div>
  );
}
