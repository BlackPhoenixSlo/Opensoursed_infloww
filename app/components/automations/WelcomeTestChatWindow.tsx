"use client";

import { Images, Paperclip, Pencil, Undo2, X } from "lucide-react";
import { useEffect, useReducer, useRef, useState, type ChangeEvent, type KeyboardEvent } from "react";

import { PHOTO_TYPES, readPhoto } from "@/components/automations/FullAiTestChatWindows";
import {
  botLine, buildTurnPayload, canAttach, canBuy, chatTitle, droppedRequest, earlyLine, endError, endLine, fanCardRows, FAN_NAME_MAX, graduatedMark, FAN_TEXT_MAX, gifLine, latestRating, nextPick, paceLine, photoStep as isPhotoStep,
  pickLine, progressLine, rateLine, rejoining, sellLine, settingsLine, signalLine,
  type Bubble, type ClosingPpv, type TurnPayload, type TurnResponse, type WelcomeTestState,
} from "@/components/automations/welcomeTestChat";
import { loadTestPic, picTitle, TEST_PICS, type TestPic } from "@/components/automations/welcomeTestPics";
import { playing, seenShown, typingShown, waitMs } from "@/components/automations/welcomePlayback";
import { canSendLine, canUnsendAt, initWelcomeTurn, welcomeTurnReducer } from "@/components/automations/welcomeTestTurn";
import { INLINE_EDIT, InsightsBlock, InsightsRow, NickEdit } from "@/components/chat/FanDrawerParts";
import { OfRichText } from "@/components/chat/OfRichText";
import { PicRatingGrid } from "@/components/chat/PicRatingGrid";
import { PPV_BORDER, PPV_FILL, ppvPriceLabel } from "@/components/chat/PpvStatus";
import { MediaStrip } from "@/components/settings/MediaStrip";
import { IfButton, IfTextArea } from "@/components/ui/infloww";
import { DescribeVaultButton } from "@/components/vault/DescribeVaultButton";
import { JsonBlock } from "@/components/ui/JsonBlock";
import { usePricePlatform } from "@/hooks/usePricePlatform";
import { MEDIA_PLACEHOLDER } from "@/lib/mediaUrl";
import { MP } from "@/lib/messagesPro";
import { giphyUrl } from "@/lib/ofMedia";
import { relay } from "@/lib/relay";
import type { VaultMedia } from "@/lib/relay";
import { cn } from "@/lib/utils";

const newChatId = () => `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 10)}`;
const message = (e: unknown) => (e instanceof Error && e.message) || "Request failed";
const G = MP.ours.WelcomeTestChatWindow;

export function WelcomeTestChat({ accountId, media, tuning = null, unsaved = false, welcome = "" }: {
  accountId: string; media: VaultMedia[]; tuning?: Record<string, unknown> | null; unsaved?: boolean; welcome?: string;
}) {
  const [state, dispatch] = useReducer(welcomeTurnReducer, undefined, initWelcomeTurn);
  const fired = useRef(0);
  const sent = useRef<TurnPayload | null>(null);
  const endRef = useRef<HTMLDivElement>(null);
  const tuningRef = useRef(tuning);
  useEffect(() => { tuningRef.current = tuning; }, [tuning]);

  useEffect(() => {
    const again = rejoining(state);
    const key = again ? -state.seq : state.seq;
    if (!state.inFlight || fired.current === key) return;
    fired.current = key;
    const body = again ? sent.current : buildTurnPayload(state, accountId, tuningRef.current);
    if (!body) return;
    sent.current = body;
    const { chat_id: chatId } = body;
    const seq = state.seq;
    relay.post<TurnResponse>("/admin/welcome-chatter/test/turn", body, { accountId })
      .then((result) => dispatch({ type: "result", chatId, seq, result }))
      .catch((e) => dispatch(droppedRequest(e)
        ? { type: "dropped", chatId, seq, error: message(e), visible: document.visibilityState === "visible" }
        : { type: "failed", chatId, seq, error: message(e) }));
  }, [state, accountId]);

  useEffect(() => {
    const onShow = () => { if (document.visibilityState === "visible") dispatch({ type: "visible" }); };
    document.addEventListener("visibilitychange", onShow);
    return () => document.removeEventListener("visibilitychange", onShow);
  }, []);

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
  const attachFrom = (load: () => Promise<string>) => {
    const token = nextPick(state);
    dispatch({ type: "picking" });
    load().then((photo) => { setPickError(null); dispatch({ type: "attach", photo, ...token }); },
      (err: Error) => setPickError(err.message));
  };
  const onPick = (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (file) attachFrom(() => readPhoto(file));
  };
  const [picsOpen, setPicsOpen] = useState(false);
  const onPreset = (p: TestPic) => {
    setPicsOpen(false);
    attachFrom(() => loadTestPic(p));
  };
  const onName = (name: string) => dispatch({ type: "fan_name", name });
  const started = state.chatId !== null;
  const progress = progressLine(state);
  const end = endLine(state);
  const endErr = endError(state);
  const rate = rateLine(state);
  const early = earlyLine(state);
  const attachable = canAttach(state);
  const busy = playing(state);
  const bot = botLine(state);
  const sell = sellLine(state.sell);
  const photoStep = isPhotoStep(state);

  return (
    <section aria-label="Test chat" className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className={cn(G.meta, unsaved && tuning ? "text-warn" : "text-muted")}>
          You are the fan. {settingsLine(tuning, unsaved)}; nothing is sent to OnlyFans.
        </p>
        <div className="flex items-center gap-3">
          <IfButton variant={started ? undefined : "primary"} onClick={() => dispatch({ type: "start", chatId: newChatId(), welcome })}>
            {started ? "New chat" : "Start"}
          </IfButton>
        </div>
      </div>
      <FanCard state={state} onName={onName} />
      {started && (
        <div className={cn(G.meta, "text-fg-dim")}>
          {progress && <span className="text-muted">{progress}</span>}
          {early && <p data-testid="early-close" className="text-muted">{early}</p>}
          {rate && <p data-testid="rate-step" className="text-muted">{rate}</p>}
          {state.rate?.fields && <PicRatingGrid rating={{ ...state.rate, desc: null }} testId="rate-grid" />}
          {bot && <p data-testid="bot-step" className="text-muted">{bot}</p>}
          {state.bot?.fields && <PicRatingGrid rating={{ ...state.bot, desc: null }} testId="bot-grid" />}
          <JsonBlock label="Rating JSON" value={state.ratingJson} testId="rating-json" className="mt-1" />
        </div>
      )}
      <div className={cn(G.frame, "border-border")}>
        <TestChatHeader state={state} onName={onName} />
        <div className={G.window}>
          {!started && (
            <p className={cn(G.empty, "m-auto text-muted")}>
              {welcome.trim() ? "Press Start: the chat opens with the welcome message, then it is your turn." : "Press Start: the AI opens the chat."}
            </p>
          )}
          {state.messages.slice(0, state.shown).map((b, i) => (
            <div key={i}>
              {b.ppv ? <ClosingBubble ppv={b.ppv} accountId={accountId} media={media} />
                : <ChatBubble bubble={b} onUnsend={canUnsendAt(state, i) ? () => dispatch({ type: "unsend", n: i }) : undefined} />}
              {b.ppv && !("pct" in b.ppv) && (
                <p data-testid="close-pick" className={cn(G.meta, "text-right text-muted")}>{pickLine(b.ppv)}</p>
              )}
              {b.ppv && !("pct" in b.ppv) && sell && (
                <p data-testid="sell-arm" className={cn(G.meta, "text-right text-muted")}>{sell}</p>
              )}
              {state.turns[i] && (
                <p data-testid="pace" className={cn(G.meta, "text-right text-muted")}>{paceLine(state.turns[i])}</p>
              )}
              {state.turns[i] && gifLine(state.turns[i]) && (
                <p data-testid="gif-verdict" className={cn(G.meta, "text-right text-muted")}>{gifLine(state.turns[i])}</p>
              )}
              {signalLine(state.signals[i]) && (
                <p data-testid="signal" className={cn(G.meta, "text-right text-muted")}>{signalLine(state.signals[i])}</p>
              )}
              {state.marks.includes(i) && (
                <p data-testid="graduated-mark" className={cn(G.endLine, "text-muted")}>{graduatedMark(state)}</p>
              )}
            </div>
          ))}
          {state.lines.queued.map((text, i) => (
            <ChatBubble key={`q${i}`} bubble={{ dir: "in", text }} />
          ))}
          {seenShown(state) && <p data-testid="seen" className={cn(G.meta, "text-muted")}>Seen</p>}
          {typingShown(state) && <Dots />}
          {busy && (
            <div className="flex justify-end">
              <IfButton onClick={() => dispatch({ type: "skip" })}>Skip wait</IfButton>
            </div>
          )}
          {end && !busy && <p role="status" className={cn(G.endLine, "text-muted")}>{end}</p>}
          {endErr && !busy && (
            <div data-testid="end-error" className="flex flex-col items-center gap-2">
              <p role="alert" className={cn(G.endLine, "text-err")}>{endErr.text}</p>
              {endErr.describe && <DescribeVaultButton accountId={accountId} />}
            </div>
          )}
          {state.error && (
            <div className="flex items-center gap-2 text-xs text-err">
              <span role="alert">{state.error}</span>
              <IfButton onClick={() => dispatch({ type: "retry" })}>Retry</IfButton>
            </div>
          )}
          <div ref={endRef} />
        </div>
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
      {started && !state.ended && picsOpen && (
        <div role="group" aria-label="Test pics" className="flex flex-wrap gap-2">
          {TEST_PICS.map((p) => (
            <button key={p.id} type="button" title={picTitle(p)} disabled={!attachable} onClick={() => onPreset(p)}
              className="flex w-16 shrink-0 flex-col items-center gap-1 disabled:opacity-50">
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img src={p.thumb} alt="" loading="lazy" className="h-16 w-16 rounded-md object-cover" />
              <span className={cn(G.meta, "text-center text-fg-dim")}>{p.label}</span>
            </button>
          ))}
        </div>
      )}
      {started && !state.ended && (
        <div className="flex items-end gap-2">
          <input ref={fileRef} type="file" accept={PHOTO_TYPES} className="hidden" onChange={onPick}
            data-testid="photo-input" />
          <IfButton size="lg" icon={Paperclip} aria-label="Attach photo" title="Attach photo" disabled={!attachable}
            onClick={() => fileRef.current?.click()} />
          <IfButton size="lg" icon={Images} aria-label="Test pics" title="Test pics (Wikimedia Commons)"
            aria-expanded={picsOpen} disabled={!attachable} onClick={() => setPicsOpen((o) => !o)} />
          <IfTextArea aria-label="Fan message" rows={2} placeholder="Type as the fan…" value={state.text}
            onChange={(e) => dispatch({ type: "edit", text: e.target.value })} onKeyDown={onKey} className="min-h-10"
            maxLength={FAN_TEXT_MAX} />
          <IfButton variant="primary" size="lg" disabled={!canSendLine(state)} onClick={() => dispatch({ type: "send" })}>Send</IfButton>
        </div>
      )}
    </section>
  );
}

function FanCard({ state, onName }: { state: WelcomeTestState; onName: (name: string) => void }) {
  const rating = latestRating(state);
  return (
    <div data-testid="fan-card">
      <InsightsBlock title="Fan" trail={rating?.bucket ? (
        <div className="px-3 pb-2">
          <div className={cn(MP.ours.FanDrawer.timelineLabel, "text-fg-dim uppercase")}>Pic rating</div>
          <PicRatingGrid rating={rating} cellClass={MP.ours.FanDrawer.profileText} testId="card-rating" />
        </div>
      ) : undefined}>
        <InsightsRow
          term={<label htmlFor="wtc-fan-name" title="His OnlyFans display name; the AI sees it like a live fan's">OF name</label>}
          value={
            <NickEdit fieldId="wtc-fan-name">
              <input id="wtc-fan-name" type="text" value={state.fanName} maxLength={FAN_NAME_MAX}
                onChange={(e) => onName(e.target.value)} className={INLINE_EDIT} />
            </NickEdit>
          }
        />
        <InsightsRow term="Nickname" value={<span data-testid="card-nickname" className="break-words">{state.nickname || "—"}</span>} />
        {fanCardRows(state.facts).map(([k, v]) => (
          <InsightsRow key={k} term={k} value={<span data-testid={`card-${k.toLowerCase()}`} className="break-words">{v}</span>} />
        ))}
      </InsightsBlock>
    </div>
  );
}

function TestChatHeader({ state, onName }: { state: WelcomeTestState; onName: (name: string) => void }) {
  const [renaming, setRenaming] = useState(false);
  const title = chatTitle(state);
  const done = () => setRenaming(false);
  return (
    <header data-testid="test-chat-header" className={cn(MP.chatHeader.bar,
      "grid content-center items-center border-[var(--inf-rule,var(--color-border))] bg-[var(--inf-pane,var(--color-panel))]")}>
      <span aria-hidden className={cn(MP.fanList.avatar, MP.messageList.avatarIn,
        "col-start-1 row-start-1 row-end-3 grid place-items-center bg-[var(--inf-fan-avatar,var(--color-bg-elev-1))] text-fg")}>
        {title.trim().charAt(0).toUpperCase()}
      </span>
      <div className={cn(MP.chatHeader.nameRow, "col-start-2 col-end-5 row-start-1 flex min-w-0 items-center")}>
        {renaming ? (
          <input aria-label="Rename fan" type="text" autoFocus value={state.fanName} maxLength={FAN_NAME_MAX}
            onChange={(e) => onName(e.target.value)} onBlur={done}
            onKeyDown={(e) => { if (e.key === "Enter" || e.key === "Escape") done(); }}
            className={cn(MP.chatHeader.name, INLINE_EDIT, "text-left")} />
        ) : (
          <>
            <span data-testid="header-name" className={cn(MP.chatHeader.name, "min-w-0 truncate")} title={title}>{title}</span>
            <button type="button" onClick={() => setRenaming(true)} title="Edit OF name" aria-label="Edit OF name"
              className="flex-none text-fg-dim hover:text-fg">
              <Pencil aria-hidden className={MP.chatHeader.editName} />
            </button>
          </>
        )}
      </div>
      <span className={cn(MP.chatHeader.status, "col-start-2 col-end-5 row-start-2 flex min-w-0 items-center truncate text-fg-dim")}>
        OF name {state.fanName.trim() || "—"}
      </span>
    </header>
  );
}

function GifBubble({ gif, tag }: { gif: string; tag?: string }) {
  const [failed, setFailed] = useState(false);
  const src = failed ? MEDIA_PLACEHOLDER : giphyUrl(gif);
  return (
    <div className="flex justify-end">
      <div data-testid="ai-gif" className={cn("block overflow-hidden", MP.ours.MessageList.gif, MP.ours.MessageList.gifWidthCompact)}>
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img src={src} alt={`GIF ${tag}`} loading="lazy" className="h-auto w-full object-cover"
          onError={() => setFailed(true)} />
      </div>
    </div>
  );
}

function ChatBubble({ bubble, onUnsend }: { bubble: Bubble; onUnsend?: () => void }) {
  const fan = bubble.dir === "in";
  if (bubble.gif) return <GifBubble gif={bubble.gif} tag={bubble.tag} />;
  return (
    <div className={cn("flex items-center gap-1", fan ? "justify-start" : "justify-end")}>
      <div data-testid={fan ? "fan-bubble" : "ai-bubble"} className={cn(G.bubbleWidth, "whitespace-pre-wrap break-words",
        MP.messageList.bubble, fan ? MP.messageList.bubbleTailIn : MP.messageList.bubbleTailOut,
        fan ? "bg-[var(--inf-bubble-in,var(--color-bg-elev-1))] text-fg" : "bg-accent text-white", bubble.unsent && "line-through opacity-60")}>
        {/* eslint-disable-next-line @next/next/no-img-element */}
        {bubble.photo && <img src={bubble.photo} alt="His photo" className="mb-1 max-h-48 w-auto max-w-full rounded-md object-contain" />}
        {fan ? bubble.text : <OfRichText raw={bubble.text} />}
        {bubble.unsent && <span data-testid="unsent" className="block text-xs text-muted no-underline">Unsent</span>}
      </div>
      {onUnsend && <IfButton icon={Undo2} aria-label="Unsend his line" title="Unsend" onClick={onUnsend} />}
    </div>
  );
}

function ClosingBubble({ ppv, accountId, media }: { ppv: ClosingPpv; accountId: string; media: VaultMedia[] }) {
  const platform = usePricePlatform(accountId);
  const strip = ppv.media_ids.map((id) => media.find((m) => m.id === id) ?? { id });
  return (
    <div className="flex justify-end">
      <div data-testid="ppv" className={cn("flex flex-col whitespace-pre-wrap break-words text-fg", MP.messageList.ppv,
        PPV_BORDER, PPV_FILL)}>
        <OfRichText raw={ppv.text} className={MP.messageList.ppvTitle} />
        <MediaStrip media={strip} accountId={accountId} placeholder={MEDIA_PLACEHOLDER} />
        <div className={MP.messageList.paidTag}>{ppvPriceLabel(ppv.price_cents / 100, platform)}</div>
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
