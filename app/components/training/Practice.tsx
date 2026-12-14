"use client";


import Link from "next/link";
import { useRouter } from "next/navigation";
import { ChevronRight } from "lucide-react";
import { useState } from "react";

import {
  useCreateTrainingSession, type Catalog, type SessionRow, type Situation,
} from "@/lib/training";
import { cn } from "@/lib/utils";
import { YourDrills } from "./Drills";
import { ShiftStart } from "./StandOut";
import { timeLabel } from "./thread";
import p from "./practice.module.css";
import s from "./training.module.css";

type Opt = Situation["options"][number];

const GROUP_TONE: Record<string, string> = { "Start here": p.toneEasy, Tricky: p.toneMid, Hard: p.toneHard };

export function nextOption(sits: Situation[], seen: Set<string>, within?: Situation): Opt | null {
  const pool = (within ? [within] : sits).flatMap((x) => x.options);
  if (!pool.length) return null;
  return pool.find((o) => !seen.has(o.scenario)) ?? pool[Math.floor(Math.random() * pool.length)];
}

export function PracticeHome({ catalog, mine, paid }: { catalog: Catalog; mine: SessionRow[]; paid: boolean }) {
  const router = useRouter();
  const create = useCreateTrainingSession();
  const [harder, setHarder] = useState(false);
  const sits = catalog.situations ?? [];
  const seen = new Set(mine.map((r) => r.scenario));
  const going = mine.filter((r) => r.status === "active").slice(0, 2);
  const groups = [...new Set(sits.map((x) => x.group))];
  const go = (o: Opt | null) => {
    if (!o) return;
    create.mutate({ scenario: o.scenario, ...(o.fan_type ? { fan_type: o.fan_type } : {}), ...(paid && harder ? { meter_hidden: true } : {}) },
      { onSuccess: (r) => router.push(`/training?session=${encodeURIComponent(String(r.id))}`) });
  };
  return (
    <div className={p.wrap}>
      <section className={p.hero} aria-labelledby="practice-title">
        <div className={p.heroTop}>
          <div className={p.heroText}>
            <h1 id="practice-title" className={p.title}>Practice</h1>
            <p className={p.lede}>Chat with fans copied from real OnlyFans chats. Sell like it&rsquo;s a real shift. Then see what worked.</p>
          </div>
          <button type="button" data-tour="start-practice" className={cn(s.btn, s.btnBlue, p.startBtn)} disabled={create.isPending || !sits.length}
            onClick={() => go(nextOption(sits, seen))}>
            {create.isPending ? "Starting…" : "Start practice"}
          </button>
        </div>
        <ol className={p.steps} aria-label="How it works">
          <li className={p.stepItem}><span className={p.stepNum}>1</span><span><b>Pick a fan</b><span>or press Start practice</span></span></li>
          <li className={p.stepItem}><span className={p.stepNum}>2</span><span><b>Chat and sell</b><span>watch his mood at the top</span></span></li>
          <li className={p.stepItem}><span className={p.stepNum}>3</span><span><b>Read your report</b><span>press End and Score when you&rsquo;re done</span></span></li>
        </ol>
        {create.error && <p role="alert" className={s.alertText}>{create.error.message}</p>}
      </section>

      {paid && <YourDrills />}

      <section aria-labelledby="practice-pick" className={p.pick}>
        <div className={p.pickHead}>
          <h2 id="practice-pick" className={p.h2}>Or pick a fan</h2>
          {paid && (
            <label className={p.harder}>
              <input type="checkbox" checked={harder} onChange={(e) => setHarder(e.target.checked)} />
              Harder: hide his mood
            </label>
          )}
        </div>
        {groups.map((gname) => (
          <div key={gname} className={p.group}>
            <p className={cn(p.groupName, GROUP_TONE[gname])}>{gname}</p>
            <ul className={p.cards} aria-label={gname}>
              {sits.filter((x) => x.group === gname).map((x) => {
                const real = x.options.filter((o) => o.real).length;
                return (
                  <li key={x.id}>
                    <button type="button" className={p.card} disabled={create.isPending} onClick={() => go(nextOption(sits, seen, x))}>
                      <span className={p.cardTitle}>{x.label}</span>
                      <span className={p.cardLine}>{x.line}</span>
                      {real > 0 && <span className={p.cardMeta}>{real} real {real === 1 ? "fan" : "fans"}</span>}
                    </button>
                  </li>
                );
              })}
            </ul>
          </div>
        ))}
      </section>

      <div className={p.bottom}>
        {going.length > 0 && (
          <section className={p.tile} aria-labelledby="practice-going">
            <h2 id="practice-going" className={p.tileTitle}>Keep going</h2>
            <ul className={p.going}>
              {going.map((r) => (
                <li key={r.id}>
                  <Link href={`/training?session=${encodeURIComponent(String(r.id))}`} className={p.goingRow}>
                    <span>{r.fan_name ? `${r.fan_name} · ` : ""}{r.scenario_label ?? r.scenario}<span className={p.goingTime}> · {timeLabel(r.created_at)}</span></span>
                    <span className={s.continueGo}>Continue<ChevronRight aria-hidden /></span>
                  </Link>
                </li>
              ))}
            </ul>
          </section>
        )}
        {paid && <div className={p.shift}><ShiftStart /></div>}
      </div>
    </div>
  );
}
