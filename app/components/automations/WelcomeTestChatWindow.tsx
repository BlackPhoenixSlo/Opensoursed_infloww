"use client";

import { Paperclip, X } from "lucide-react";
import { useEffect, useReducer, useRef, useState, type ChangeEvent, type KeyboardEvent } from "react";

import { PHOTO_TYPES, readPhoto } from "@/components/automations/FullAiTestChatWindows";
import {
  botLine, buildTurnPayload, canAttach, canBuy, endLine, factsLine, FAN_TEXT_MAX, gifLine, paceLine, photoStep as isPhotoStep,
  pickLine, progressLine, rateLine, settingsLine,
  type Bubble, type ClosingPpv, type TurnResponse,
} from "@/components/automations/welcomeTestChat";
import {
  canSendNow, initPlayback, playbackReducer, playing, seenShown, typingShown, waitMs,
} from "@/components/automations/welcomePlayback";
import { PicRatingGrid } from "@/components/chat/PicRatingGrid";
import { PPV_BORDER, PPV_FILL, ppvPriceLabel } from "@/components/chat/PpvStatus";
import { MediaStrip } from "@/components/settings/MediaStrip";
import { IfButton, IfTextArea } from "@/components/ui/infloww";
import { MP } from "@/lib/messagesPro";
import { giphyUrl } from "@/lib/ofMedia";
import { relay } from "@/lib/relay";
import type { VaultMedia } from "@/lib/relay";
import { cn } from "@/lib/utils";

const newChatId = () => `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 10)}`;
const message = (e: unknown) => (e instanceof Error && e.message) || "Request failed";
const G = MP.ours.WelcomeTestChatWindow;

export function WelcomeTestChat({ accountId, media, tuning = null, unsaved = false }: {
  accountId: string; media: VaultMedia[]; tuning?: Record<string, unknown> | null; unsaved?: boolean;
}) {
  const [state, dispatch] = useReducer(playbackReducer, undefined, initPlayback);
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

  const wait = waitMs(state);
  useEffect(() => {
    if (wait === null) return;
    const id = setTimeout(() => dispatch({ type: "next" }), wait);
    return () => clearTimeout(id);
  }, [wait, state.beats, state.phase]);

  useEffect(() => {
    endRef.current?.scrollIntoView?.({ block: "nearest" });
  }, [state.shown, state.phase, state.inFlight, state.ended]);

  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      dispatch({ type: "send" });
    }
  };
  const fileRef = useRef<HTMLInputElement>(null);
  const [pickError, setPickError] = useState<string | null>(null);
  const onPick = (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    readPhoto(file).then((photo) => { setPickError(null); dispatch({ type: "attach", photo }); },
      (err: Error) => setPickError(err.message));
  };
  const started = state.chatId !== null;
  const progress = progressLine(state);
  const end = endLine(state);
  const rate = rateLine(state);
  const attachable = canAttach(state);
  const busy = playing(state);
  const ended = busy ? null : state.ended;
  const bot = botLine(state);
  const photoStep = isPhotoStep(state);

  return (
    <section aria-label="Test chat" className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className={cn(G.meta, unsaved && tuning ? "text-warn" : "text-muted")}>
          You are the fan. {settingsLine(tuning, unsaved)}; nothing is sent to OnlyFans.
        </p>
        <div className="flex items-center gap-3">
          <label className="flex items-center gap-2 text-fg-dim">
            <input type="checkbox" checked={state.botOpener}
              onChange={(e) => dispatch({ type: "bot_opener", on: e.target.checked })} />
            <span className={G.meta}>Force the bot opener</span>
          </label>
          <IfButton variant={started ? undefined : "primary"} onClick={() => dispatch({ type: "start", chatId: newChatId() })}>
            {started ? "New chat" : "Start"}
          </IfButton>
        </div>
      </div>
      {started && (
        <div className={cn(G.meta, "text-fg-dim")}>
          <span data-testid="facts">{factsLine(state.facts)}</span>
          {progress && <span className="text-muted"> · {progress}</span>}
          {rate && <p data-testid="rate-step" className="text-muted">{rate}</p>}
          {state.rate?.fields && <PicRatingGrid rating={{ ...state.rate, desc: null }} testId="rate-grid" />}
          {bot && <p data-testid="bot-step" className="text-muted">{bot}</p>}
          {state.bot?.fields && <PicRatingGrid rating={{ ...state.bot, desc: null }} testId="bot-grid" />}
        </div>
      )}
      <div className={cn(G.window, "border-border")}>
        {!started && <p className={cn(G.empty, "m-auto text-muted")}>Press Start: the AI opens the chat.</p>}
        {state.messages.slice(0, state.shown).map((b, i) => (
          <div key={i}>
            {b.ppv ? <ClosingBubble ppv={b.ppv} accountId={accountId} media={media} /> : <ChatBubble bubble={b} />}
            {b.ppv && !("pct" in b.ppv) && (
              <p data-testid="close-pick" className={cn(G.meta, "text-right text-muted")}>{pickLine(b.ppv)}</p>
            )}
            {state.turns[i] && (
              <p data-testid="pace" className={cn(G.meta, "text-right text-muted")}>{paceLine(state.turns[i])}</p>
            )}
            {state.turns[i] && gifLine(state.turns[i]) && (
              <p data-testid="gif-verdict" className={cn(G.meta, "text-right text-muted")}>{gifLine(state.turns[i])}</p>
            )}
          </div>
        ))}
        {seenShown(state) && <p data-testid="seen" className={cn(G.meta, "text-muted")}>Seen</p>}
        {typingShown(state) && <Dots />}
        {busy && (
          <div className="flex justify-end">
            <IfButton onClick={() => dispatch({ type: "skip" })}>Skip wait</IfButton>
          </div>
        )}
        {ended?.ppv && <ClosingBubble ppv={ended.ppv} accountId={accountId} media={media} />}
        {ended?.ppv && (
          <p data-testid="close-pick" className={cn(G.meta, "text-right text-muted")}>{pickLine(ended.ppv)}</p>
        )}
        {end && !busy && <p role="status" className={cn(G.endLine, "text-muted")}>{end}</p>}
        {state.error && (
          <div className="flex items-center gap-2 text-xs text-err">
            <span role="alert">{state.error}</span>
            <IfButton onClick={() => dispatch({ type: "retry" })}>Retry</IfButton>
          </div>
        )}
        <div ref={endRef} />
      </div>
      {started && !state.ended && (photoStep || state.photo || pickError) && (
        <div className="flex flex-wrap items-center gap-2">
          {state.photo && (
            <>
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img src={state.photo} alt="Attached photo" className="h-14 w-14 rounded-md object-cover" />
              <IfButton icon={X} aria-label="Remove photo" onClick={() => dispatch({ type: "detach" })}>Remove</IfButton>
            </>
          )}
          {state.rate && (
            <IfButton disabled={!canBuy(state)} onClick={() => dispatch({ type: "bought" })}>He bought the PPV</IfButton>
          )}
          {pickError && <span role="alert" className="text-xs text-err">{pickError}</span>}
        </div>
      )}
      {started && !state.ended && (
        <div className="flex items-end gap-2">
          {photoStep && (
            <>
              <input ref={fileRef} type="file" accept={PHOTO_TYPES} className="hidden" onChange={onPick}
                data-testid="photo-input" />
              <IfButton size="lg" icon={Paperclip} aria-label="Attach photo" title="Attach photo" disabled={!attachable}
                onClick={() => fileRef.current?.click()} />
            </>
          )}
          <IfTextArea aria-label="Fan message" rows={2} placeholder="Type as the fan…" value={state.text}
            onChange={(e) => dispatch({ type: "edit", text: e.target.value })} onKeyDown={onKey} className="min-h-10"
            maxLength={FAN_TEXT_MAX} />
          <IfButton variant="primary" size="lg" disabled={!canSendNow(state)} onClick={() => dispatch({ type: "send" })}>Send</IfButton>
        </div>
      )}
    </section>
  );
}

function ChatBubble({ bubble }: { bubble: Bubble }) {
  const fan = bubble.dir === "in";
  if (bubble.gif) {
    return (
      <div className="flex justify-end">
        <div data-testid="ai-gif" className={cn("block overflow-hidden", MP.ours.MessageList.gif, MP.ours.MessageList.gifWidthCompact)}>
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img src={giphyUrl(bubble.gif)} alt={`GIF ${bubble.tag}`} loading="lazy" className="h-auto w-full object-cover" />
        </div>
      </div>
    );
  }
  return (
    <div className={cn("flex", fan ? "justify-start" : "justify-end")}>
      <div data-testid={fan ? "fan-bubble" : "ai-bubble"} className={cn(G.bubbleWidth, "whitespace-pre-wrap break-words",
        MP.messageList.bubble, fan ? MP.messageList.bubbleTailIn : MP.messageList.bubbleTailOut,
        fan ? "bg-[var(--inf-bubble-in,var(--color-bg-elev-1))] text-fg" : "bg-accent text-white")}>
        {/* eslint-disable-next-line @next/next/no-img-element */}
        {bubble.photo && <img src={bubble.photo} alt="His photo" className="mb-1 max-h-48 w-auto max-w-full rounded-md object-contain" />}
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
