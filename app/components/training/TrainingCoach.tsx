"use client";


import { fmtPrice } from "@/lib/format";
import type { Coaching, CoachPoint } from "@/lib/training";
import { cn } from "@/lib/utils";
import { moodOf, reasonWords } from "./meterWords";
import s from "./training.module.css";

function MoodChart({ line, points }: { line: Coaching["mood_line"]; points: CoachPoint[] }) {
  if (line.length < 2) return null;
  const W = 260, H = 84, n = line.length;
  const x = (i: number) => 6 + (i * (W - 12)) / (n - 1);
  const y = (v: number | null | undefined) => H - 6 - (Math.max(0, Math.min(100, v ?? 0)) * (H - 12)) / 100;
  const path = (k: "chance" | "staying" | "trust") => line.some((m) => m[k] == null) ? ""
    : line.map((m, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(m[k]).toFixed(1)}`).join(" ");
  const at = (turn: number) => line.findIndex((m) => m.turn === turn);
  return (
    <figure className="m-0">
      <svg viewBox={`0 0 ${W} ${H}`} className="block h-auto w-full" role="img"
        aria-label={`His mood over ${n} replies: his chance of buying went from ${line[0].chance ?? 0}% to ${line[n - 1].chance ?? 0}%`}>
        <line x1="6" x2={W - 6} y1={y(50)} y2={y(50)} stroke="currentColor" strokeOpacity="0.12" strokeDasharray="3 3" />
        {points.map((p) => at(p.turn) >= 0 && (
          <line key={p.turn} x1={x(at(p.turn))} x2={x(at(p.turn))} y1="4" y2={H - 4}
            stroke={p.kind === "drop" ? "#ef4444" : "#22c55e"} strokeOpacity="0.45" strokeWidth="2" />
        ))}
        <path d={path("trust")} fill="none" stroke="#7048E8" strokeWidth="1.5" strokeOpacity="0.7" />
        <path d={path("staying")} fill="none" stroke="#5C6B82" strokeWidth="1.5" strokeOpacity="0.8" />
        <path d={path("chance")} fill="none" stroke="currentColor" strokeOpacity="0.5" strokeWidth="2" />
        {line.map((m, i) => <circle key={m.turn} cx={x(i)} cy={y(m.chance)} r="3.5" fill={moodOf(m.mood).color}><title>{moodOf(m.mood).word}</title></circle>)}
      </svg>
      <figcaption className="mt-1 flex flex-wrap gap-x-3 gap-y-0.5 text-[11px] text-[var(--ink-2,#888)]">
        <span><span className="opacity-60">━</span> chance he buys (dots: his mood)</span>
        <span><span className="text-[#5C6B82]">━</span> staying</span>
        <span><span className="text-[#7048E8]">━</span> trust</span>
        <span><span className="text-[#ef4444]">┃</span> where he cooled</span>
      </figcaption>
    </figure>
  );
}

function Point({ p, onJump }: { p: CoachPoint; onJump: (ids: (number | string)[]) => void }) {
  const reasons = p.reasons.map((r) => ({ ...r, words: reasonWords(r.key, r.change) })).filter((r) => r.words);
  return (
    <li className={cn("rounded-xl border p-3", p.kind === "drop" ? "border-[#ef4444]/30 bg-[#ef4444]/[0.04]" : "border-[#22c55e]/30 bg-[#22c55e]/[0.04]")}>
      <p className="m-0 text-[12px] font-semibold">
        {p.kind === "drop" ? "He cooled" : "He warmed up"}: <span className="capitalize">{p.mood_before}</span> → <span className="capitalize">{p.mood_after}</span>
      </p>
      {p.his_before.length > 0 && <p className="m-0 mt-1.5 text-[12px] text-[var(--ink-2,#888)]">He said: “{p.his_before.join(" ")}”</p>}
      {p["her"].length > 0 && (
        <button type="button" onClick={() => onJump(p.message_ids)} className="mt-1 block text-left text-[12px] hover:underline">
          You said: “{p["her"].join(" ")}”
        </button>
      )}
      {reasons.length > 0 && (
        <ul aria-label="Why it moved" className="m-0 mt-1.5 flex list-none flex-wrap gap-x-3 gap-y-0.5 p-0 text-[12px]">
          {reasons.map((r) => <li key={r.key} className={r.change > 0 ? "text-ok" : "text-err"}>{r.change > 0 ? "▲" : "▼"} {r.words}</li>)}
        </ul>
      )}
      {p.better && (
        <div className="mt-2 rounded-lg bg-[var(--surface-2,rgba(0,0,0,0.04))] p-2">
          <p className="m-0 text-[11px] font-semibold uppercase tracking-wide text-[var(--ink-2,#888)]">A better reply</p>
          {p.better.split("\n").map((l, i) => /^\[send a set\]$/i.test(l.trim())
            ? <p key={i} className="m-0 mt-1.5 inline-block rounded-full bg-ok/15 px-2 py-0.5 text-[12px] font-semibold text-ok">→ then send him a set</p>
            : <p key={i} className="m-0 mt-1 text-[13px]">{l}</p>)}
        </div>
      )}
    </li>
  );
}

export function TrainingCoach({ coach, onJump }: { coach: Coaching; onJump: (ids: (number | string)[]) => void }) {
  const real = coach.real;
  return (
    <section aria-label="Coaching" className="mt-5 flex flex-col gap-3">
      <h3 className={s.reportH3}>How his mood moved</h3>
      <MoodChart line={coach.mood_line} points={coach.turning_points} />
      {coach.turning_points.length > 0 && (
        <>
          <h3 className={s.reportH3}>Turning points</h3>
          <ol aria-label="Turning points" className="m-0 flex list-none flex-col gap-2 p-0">
            {coach.turning_points.map((p) => <Point key={`${p.kind}-${p.turn}`} p={p} onJump={onJump} />)}
          </ol>
        </>
      )}
      {real && (
        <>
          <h3 className={s.reportH3}>The real chat</h3>
          <div className="rounded-xl border border-[var(--hair,rgba(0,0,0,0.1))] p-3 text-[12px]">
            {real.beat && (
              <p className="m-0 mb-2 inline-block rounded-full bg-ok/15 px-2.5 py-0.5 text-[12px] font-semibold text-ok">You beat the real chatter</p>
            )}
            <p className="m-0">
              The real chatter made <strong>{fmtPrice(real.spent_cents)}</strong> from him ({real.bought_sets} {real.bought_sets === 1 ? "set" : "sets"});
              you made <strong>{fmtPrice(real.you_cents)}</strong>.
            </p>
            {real.what_made_him_buy && <p className="m-0 mt-1.5"><span className="text-ok">What made him buy:</span> {real.what_made_him_buy}</p>}
            {real.what_stopped_him && <p className="m-0 mt-1"><span className="text-err">What stopped him:</span> {real.what_stopped_him}</p>}
            {real.how_it_ended && <p className="m-0 mt-1 text-[var(--ink-2,#888)]">How it ended: {real.how_it_ended}</p>}
            {real.lesson && <p className="m-0 mt-1.5 font-medium">The skill: {real.lesson}</p>}
          </div>
        </>
      )}
    </section>
  );
}
