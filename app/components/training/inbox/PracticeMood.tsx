"use client";


import { InsightsBlock, RULE } from "@/components/chat/FanDrawerParts";
import { MP } from "@/lib/messagesPro";
import type { FanMood, MeterPoint, Moved, Msg } from "@/lib/training";
import { cn } from "@/lib/utils";
import { BARS, MoodFace, moodOf, reasonWords } from "../meterWords";

const MOVE: Record<string, string> = {
  greet: "says hi", chat: "chats", haggle: "haggles", ask_freebie: "asks for a freebie", object: "objects",
  ghost: "goes quiet", return: "comes back", claim_paid: "claims he paid", accuse_fake: "says the Creator is fake",
  test_real: "tests if the Creator is real", upsell_hint: "hints he wants more", unlock: "unlocks", unlock_react: "reacts to the unlock",
  ignore_ppv: "ignores the PPV", dispute: "disputes", complain: "complains", complain_more: "complains again",
  curious: "gets curious", custom_ask: "asks for a custom", demand_price: "asks the price", not_now: "says not now",
  reject_block: "turns the script down", rude_open: "opens rudely", away: "is away", calm_down: "calms down",
  chat_ignore_ppv: "chats, ignores the PPV", leave: "leaves", rude: "is rude",
};

type Reply = Msg & { mood: FanMood };

function Ring({ value, color }: { value: number; color: string }) {
  const r = 34, c = 2 * Math.PI * r;
  return (
    <span className={cn(MP.ours.PracticeMood.ring, "relative inline-grid shrink-0 place-items-center")}>
      <svg className="block size-full" viewBox="0 0 88 88" role="img" aria-label={`Chance he buys the next set: ${value}%`}>
        <circle cx="44" cy="44" r={r} stroke="var(--inf-rule,var(--color-border))" strokeWidth="8" fill="none" />
        <circle cx="44" cy="44" r={r} stroke={color} strokeWidth="8" fill="none" strokeLinecap="round" strokeDasharray={c}
          strokeDashoffset={c * (1 - Math.max(0, Math.min(100, value)) / 100)} transform="rotate(-90 44 44)"
          className="transition-[stroke-dashoffset,stroke] duration-700 ease-out" />
      </svg>
      <span className="absolute flex flex-col items-center leading-none">
        <span className={cn(MP.ours.PracticeMood.ringValue, "tabular-nums")}>{value}%</span>
        <span className={cn(MP.ours.PracticeMood.ringLabel, "text-fg-dim")}>buys next</span>
      </span>
    </span>
  );
}

function Reasons({ moved, max = 4 }: { moved: Moved[] | undefined; max?: number }) {
  const rs = (moved ?? []).map((r) => ({ ...r, words: reasonWords(r.key, r.change) })).filter((r) => r.words).slice(0, max);
  if (rs.length === 0) return null;
  return (
    <ul aria-label="Why it moved" className={cn(MP.ours.PracticeMood.reasons, "flex list-none flex-col")}>
      {rs.map((r) => (
        <li key={r.key} className="flex items-baseline gap-2">
          <span className={cn("w-3 shrink-0 font-bold", r.change > 0 ? "text-ok" : "text-err")}>{r.change > 0 ? "↑" : "↓"}</span>
          <span>{r.words}</span>
        </li>
      ))}
    </ul>
  );
}

function Line({ replies, onJump }: { replies: (Reply & { mood: FanMood & { point: MeterPoint } })[]; onJump: (ids: (number | string)[]) => void }) {
  if (replies.length < 2) return null;
  const W = 240, H = 70, n = replies.length;
  const x = (i: number) => 8 + (i * (W - 16)) / (n - 1);
  const y = (v: number) => H - 8 - (Math.max(0, Math.min(100, v)) * (H - 16)) / 100;
  const pts = replies.map((m, i) => `${x(i).toFixed(1)},${y(m.mood.point.chance ?? 0).toFixed(1)}`).join(" ");
  return (
    <figure className="m-0">
      <svg viewBox={`0 0 ${W} ${H}`} className="block h-auto w-full" role="img"
        aria-label={`His chance of buying across ${n} replies, from ${replies[0].mood.point.chance}% to ${replies[n - 1].mood.point.chance}%`}>
        <polyline points={pts} fill="none" stroke="currentColor" strokeOpacity="0.35" strokeWidth="2" strokeLinejoin="round" />
        {replies.map((m, i) => (
          <circle key={m.id} cx={x(i)} cy={y(m.mood.point.chance ?? 0)} r="4.5" fill={moodOf(m.mood.point.mood).color}
            className="cursor-pointer" onClick={() => onJump([m.id])}>
            <title>{`${moodOf(m.mood.point.mood).word}, ${m.mood.point.chance}%`}</title>
          </circle>
        ))}
      </svg>
      <figcaption className={cn(MP.ours.PracticeMood.caption, "text-fg-dim")}>His chance of buying, reply by reply. Each dot is his mood.</figcaption>
    </figure>
  );
}

export function PracticeMood({ messages, onJump }: { messages: Msg[]; onJump: (ids: (number | string)[]) => void }) {
  const replies = messages.filter((m): m is Reply => m.side === "fan" && !!m.mood);
  const read = replies.filter((m): m is Reply & { mood: FanMood & { point: MeterPoint } } =>
    !!m.mood.point && typeof m.mood.point.ready === "number");
  const now = read[read.length - 1];
  const nm = now ? moodOf(now.mood.point.mood) : null;
  return (
    <InsightsBlock title="Fan mood">
      <p className={cn(MP.insights.metricKey, "text-fg-dim")}>Only trainers see this. The trainee sees the mood and a word on each bar.</p>
      <div className={RULE} />
      {replies.length === 0 ? (
        <p className={cn(MP.insights.metricPlain, "text-fg-dim")}>He hasn’t replied yet.</p>
      ) : (
        <div className="flex flex-col gap-3">
          {now && nm && (
            <section aria-label="Where he is now" className="flex flex-col gap-3">
              <div className="flex items-center gap-3">
                <Ring value={now.mood.point.chance ?? 0} color={nm.color} />
                <div className="flex min-w-0 flex-col gap-1.5">
                  <span className={cn(MP.ours.PracticeMood.moodPill, "flex w-fit items-center text-white first-letter:uppercase")}
                    style={{ backgroundColor: nm.color }}>
                    <MoodFace mood={nm.word} className={MP.ours.PracticeMood.moodFace} />{nm.word.charAt(0).toUpperCase() + nm.word.slice(1)}
                  </span>
                  <span className={cn(MP.ours.PracticeMood.fact, "text-fg-dim")}>{nm.fact}.</span>
                </div>
              </div>
              <div className="flex flex-col gap-1.5">
                {BARS.map((b) => {
                  const v = now.mood.point[b.key] ?? 0;
                  return (
                    <div key={b.key} className={cn(MP.ours.PracticeMood.barRow, "grid items-center")}>
                      <span className={cn(MP.insights.metricKey, "text-fg-dim")}>{b.label}</span>
                      <span className="h-1.5 overflow-hidden rounded-full bg-[var(--inf-rule,var(--color-border))]" role="img" aria-label={`${b.label} ${v} of 100`}>
                        <span className="block h-full rounded-full transition-[width] duration-700" style={{ width: `${Math.max(3, v)}%`, backgroundColor: nm.color }} />
                      </span>
                      <span className={cn(MP.insights.metricKey, "text-right tabular-nums")}>{v}</span>
                    </div>
                  );
                })}
                <p className={cn(MP.ours.PracticeMood.barNote, "text-fg-dim")}>50 = a typical moment in the Creator’s real chats.</p>
              </div>
              {(now.mood.moved?.length ?? 0) > 0 && (
                <div className="flex flex-col gap-1">
                  <span className={cn(MP.insights.metricKey, MP.ours.PracticeMood.movedHead)}>Why it moved on his last reply</span>
                  <Reasons moved={now.mood.moved} />
                </div>
              )}
              <Line replies={read} onJump={onJump} />
            </section>
          )}
          <div className={RULE} />
          <ol aria-label="Fan mood by reply" className="flex flex-col">
            {[...replies].reverse().map((m, i) => {
              const p = m.mood.point;
              const mm = p ? moodOf(p.mood) : null;
              return (
                <li key={m.id}>
                  {i > 0 && <div className={RULE} />}
                  <button type="button" onClick={() => onJump([m.id])}
                    className={cn(MP.ours.PracticeMood.replyQuote, "block w-full truncate text-left italic text-[var(--inf-accent-text,var(--color-accent))] hover:underline")}>
                    “{m.text || "…"}”
                  </button>
                  <p className={cn(MP.insights.metricKey, MP.ours.PracticeMood.moves, "text-fg-dim")}>
                    {m.mood.moves.map((mv) => MOVE[mv] ?? mv.replace(/_/g, " ")).join(", ") || "replies"}
                  </p>
                  <div className="mt-1.5 flex flex-wrap items-center gap-2">
                    {mm && p && (
                      <>
                        <span className={cn(MP.ours.PracticeMood.tag, "text-white first-letter:uppercase")} style={{ backgroundColor: mm.color }}>{mm.word}</span>
                        {typeof p.chance === "number" && <span className={cn(MP.ours.PracticeMood.tagNote, "tabular-nums text-fg-dim")}>{p.chance}% buys next</span>}
                      </>
                    )}
                    <span className={cn(MP.ours.PracticeMood.tag,
                      m.mood.earned_buy ? "bg-ok/15 text-ok" : "bg-[var(--inf-rule,var(--color-border))] text-fg-dim")}>
                      {m.mood.earned_buy ? "Earned the buy" : "Not ready to buy"}
                    </span>
                  </div>
                  {m !== now && <div className="mt-1.5"><Reasons moved={m.mood.moved} max={2} /></div>}
                </li>
              );
            })}
          </ol>
        </div>
      )}
    </InsightsBlock>
  );
}
