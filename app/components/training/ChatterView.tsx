"use client";


import Link from "next/link";
import { ArrowLeft, Check, ChevronRight, X } from "lucide-react";
import { useState } from "react";

import { useChatterPage, useTrainingCatalog, type Assignment, type ChatterPage } from "@/lib/training";
import { cn } from "@/lib/utils";
import { AssignDrill, DrillList } from "./Drills";
import { band, timeLabel } from "./thread";
import s from "./training.module.css";

const CHECKS: Record<keyof ChatterPage["ready_checks"], string> = {
  five_scored_chats: "At least 5 scored chats",
  average_70_last_five: "Average of 70 or more over the last 5",
  two_real_fans_passed: "2 real-fan chats at 65 or more",
  no_selling_mistakes_last_three: "No selling mistakes in the last 3",
};

export function ChatterView({ chatterKey }: { chatterKey: string }) {
  const catalogQ = useTrainingCatalog();
  const q = useChatterPage(chatterKey);
  const trainer = !!catalogQ.data && catalogQ.data.me.role !== "trainee";
  const [drill, setDrill] = useState<null | { recheck?: Assignment }>(null);
  const p = q.data;
  return (
    <div className={s.page}>
      <Link href="/training" className={s.backLink}><ArrowLeft aria-hidden />Training</Link>
      {q.isError ? (
        <p role="alert" className={s.alertText}>{q.error.message}</p>
      ) : !p ? (
        <p role="status" className={s.loadingLine}><span className={s.spinner} aria-hidden />Loading…</p>
      ) : (
        <>
          <header className={s.chatterHead}>
            <div>
              <p className={s.eyebrow}>Chatter</p>
              <h1 className={s.panelTitle}>{p.name}</h1>
            </div>
            <span className={cn(s.readyTag, p.ready_for_live ? s.readyYes : s.readyNo)}>
              {p.ready_for_live ? "Ready for live chats" : "Not ready for live chats yet"}
            </span>
            {trainer && catalogQ.data && (
              <button type="button" className={cn(s.btn, s.btnBlue, s.btnSm)} onClick={() => setDrill({})}>Give Practice</button>
            )}
          </header>
          <dl className={s.statRow}>
            <div><dt>Chats</dt><dd>{p.chats}</dd></div>
            <div><dt>Scored</dt><dd>{p.scored}</dd></div>
            <div><dt>Average, last 5</dt><dd>{p.average_last_five ?? "–"}</dd></div>
            <div><dt>Best</dt><dd>{p.best ?? "–"}</dd></div>
            <div><dt>Beat the real chatter</dt><dd>{p.real_chatter_beaten ?? 0}</dd></div>
          </dl>
          <div className={s.layout}>
            <section className={s.panel} aria-labelledby="chatter-ready">
              <h2 id="chatter-ready" className={s.sectionTitle}>Ready for live chats</h2>
              <ul className={s.checkList}>
                {(Object.keys(CHECKS) as (keyof typeof CHECKS)[])
                  .filter((k) => k !== "two_real_fans_passed" || p.real_fan_required !== false)
                  .map((k) => (
                    <li key={k} className={p.ready_checks[k] ? "text-ok" : "text-[var(--ink-2)]"}>
                      {p.ready_checks[k] ? <Check aria-label="done" /> : <X aria-label="not yet" />} {CHECKS[k]}
                    </li>
                  ))}
              </ul>
              <h2 className={s.sectionTitle} style={{ marginTop: 28 }}>Mistakes they repeat</h2>
              {p.repeat_mistakes.length === 0 ? <p className={s.emptyText}>None repeated across chats.</p> : (
                <ul className={s.teamList} aria-label="Mistakes they repeat">
                  {p.repeat_mistakes.map((m) => (
                    <li key={m.mistake} className={s.teamRow}>
                      <span className={s.teamName}>{m.mistake}</span>
                      <Link href={`/training?session=${m.last_session}`} className={s.teamRole}>in {m.chats} chats · latest<ChevronRight aria-hidden className="inline size-3" /></Link>
                    </li>
                  ))}
                </ul>
              )}
            </section>
            <section className={s.panel} aria-labelledby="chatter-skills">
              <h2 id="chatter-skills" className={s.sectionTitle}>Skills over all chats</h2>
              {Object.keys(p.skills).length === 0 ? <p className={s.emptyText}>{p.scored ? "Their chats haven’t tested a skill yet." : "No scored chats yet."}</p> : (
                <ul className={s.skillList}>
                  {Object.entries(p.skills).map(([k, v]) => {
                    const pct = v.opportunities ? Math.round((100 * v.met) / v.opportunities) : null;
                    return (
                      <li key={k}>
                        <span className={s.skillLabel}>{v.label}</span>
                        <span className={s.skillBar} role="img" aria-label={`${v.label}: ${v.met} of ${v.opportunities}`}>
                          <span style={{ width: `${pct ?? 0}%` }} />
                        </span>
                        <span className={s.skillNum}>{pct == null ? "–" : `${v.met}/${v.opportunities}`}</span>
                      </li>
                    );
                  })}
                </ul>
              )}
            </section>
          </div>
          <div className={s.layout} style={{ marginTop: 24 }}>
            <section className={s.panel} aria-labelledby="chatter-drills">
              <h2 id="chatter-drills" className={s.sectionTitle}>Drills</h2>
              <DrillList trainee={p.key} onRecheck={trainer ? (a) => setDrill({ recheck: a }) : undefined} />
            </section>
            <section className={s.panel} aria-labelledby="chatter-recent">
              <h2 id="chatter-recent" className={s.sectionTitle}>Latest chats</h2>
              {p.recent.length === 0 ? <p className={s.emptyText}>No scored chats yet.</p> : (
                <ul className={s.teamList} aria-label="Latest chats">
                  {p.recent.map((r) => (
                    <li key={r.id} className={s.teamRow}>
                      <Link href={`/training?session=${r.id}`} className={s.teamName}>{r.scenario_label ?? r.scenario}</Link>
                      <span className="flex items-center gap-2">
                        <span className={s.teamRole}>{timeLabel(r.at)}</span>
                        {r.score != null && <span className={cn(s.scoreBadge, s[`band_${band(r.score)}`])}>{r.score}</span>}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          </div>
        </>
      )}
      {drill && catalogQ.data && p && (
        <AssignDrill catalog={catalogQ.data} trainee={{ key: p.key, name: p.name }} recheck={drill.recheck} onClose={() => setDrill(null)} />
      )}
    </div>
  );
}
