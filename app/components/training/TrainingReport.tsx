"use client";


import { Lock } from "lucide-react";

import { fmtPrice } from "@/lib/format";
import type { CategoryKey, Feedback, Msg, Score } from "@/lib/training";
import { cn } from "@/lib/utils";
import { band } from "./thread";
import { TrainingCoach } from "./TrainingCoach";
import s from "./training.module.css";

const CATEGORIES: { key: CategoryKey; label: string }[] = [
  { key: "sales", label: "Sales" },
  { key: "outcome", label: "Revenue" },
  { key: "natural", label: "Natural wording" },
  { key: "authenticity", label: "Staying in character" },
  { key: "grammar", label: "Grammar" },
];

const SEVERITY: Record<Feedback["severity"], string> = { major: "Fix this", minor: "Worth fixing", good: "Well done" };
const CATEGORY_NAME: Record<string, string> = {
  sales: "Sales", outcome: "Revenue", natural: "Wording", authenticity: "Character", grammar: "Grammar",
};

const MOVE: Record<string, string> = { chat: "chatted", block: "sent a script block", sell: "sent a PPV" };

const METHOD = {
  language: { ai: "AI check", rules: "rule check" },
  sales: { jev: "Jev shadow route", fan_state: "fan's hidden state" },
} as const;

function Ring({ value }: { value: number }) {
  const r = 52;
  const c = 2 * Math.PI * r;
  const v = Math.max(0, Math.min(100, value));
  return (
    <div className={cn(s.ring, s[`band_${band(v)}`])}>
      <svg viewBox="0 0 120 120" aria-hidden>
        <circle cx="60" cy="60" r={r} className={s.ringTrack} />
        <circle cx="60" cy="60" r={r} className={s.ringFill} strokeDasharray={`${(c * v) / 100} ${c}`} />
      </svg>
      <span className={s.ringNum} aria-label="Total score">{value}</span>
    </div>
  );
}

export function TrainingReport({ score, goal, messages, onJump, locked }: {
  score: Score;
  locked?: boolean;
  goal?: string;
  messages: Msg[];
  onJump: (ids: (number | string)[]) => void;
}) {
  const byId = new Map(messages.map((m) => [String(m.id), m]));
  const share = score.fan_budget_cents > 0 ? Math.round((score.revenue_cents / score.fan_budget_cents) * 100) : null;
  const counts = { major: 0, minor: 0, good: 0 };
  score.feedback.forEach((f) => { counts[f.severity] += 1; });
  return (
    <div className={s.report}>
      <div className={s.reportHead}>
        <Ring value={score.total} />
        <div>
          <p className={s.eyebrow}>Your score</p>
          <p className={s.reportVerdict}>
            {score.total >= 80 ? "Strong chat." : score.total >= 60 ? "Good, with gaps." : "Needs work."}
          </p>
          <p className={s.reportCounts}>
            {counts.major} to fix · {counts.minor} to improve · {counts.good} done well
          </p>
        </div>
      </div>

      {goal && <p className={s.goal}><span>What this scenario tests</span>{goal}</p>}

      {score.top_moment && (
        <button type="button" className={s.moment}
          onClick={() => onJump(score.top_moment!.evidence_ids?.length ? score.top_moment!.evidence_ids : [score.top_moment!.message_id!])}>
          <span className={s.momentHead}>
            <span className={cn(s.dot, s[`dot_${score.top_moment.severity}`])} aria-hidden />Most important moment
          </span>
          <span className={s.momentText}>{score.top_moment.text}</span>
          <span className={s.momentLink}>Show in chat</span>
        </button>
      )}

      {!locked && score.coach && <TrainingCoach coach={score.coach} onJump={onJump} />}

      {locked && (
        <section aria-label="Full report locked" className={s.locked}>
          <p className={s.lockedHead}><Lock aria-hidden />Full report locked in the demo</p>
          <p className={s.lockedText}>
            The full version adds skill by skill scores, revenue against the fan&apos;s budget, the chat in numbers,
            a turn by turn review and line by line feedback.
          </p>
        </section>
      )}

      {!locked && (<>
      {score.skills && Object.keys(score.skills).length > 0 && (
        <section aria-label="Skills" className={s.skills}>
          <h3 className={s.reportH3}>Skills this chat tested</h3>
          <ul>
            {Object.entries(score.skills).map(([k, v]) => (
              <li key={k} className={s.skillRow}>
                <span>{v.label}</span>
                <span className={cn(s.skillCount, s[`band_${band(v.opportunities ? (v.met / v.opportunities) * 100 : 0)}`])}>
                  {v.met} of {v.opportunities}
                </span>
              </li>
            ))}
          </ul>
        </section>
      )}

      <dl className={s.cats}>
        {CATEGORIES.map(({ key, label }) => {
          const c = score.categories[key];
          if (!c) return null;
          return (
            <div key={key} className={s.cat}>
              <div className={s.catHead}>
                <dt>{label}</dt>
                <dd>{c.score}</dd>
              </div>
              <div className={cn(s.meter, s[`band_${band(c.score)}`])} aria-hidden>
                <span style={{ width: `${Math.max(0, Math.min(100, c.score))}%` }} />
              </div>
              {c.note && <p className={s.catNote}>{c.note}</p>}
            </div>
          );
        })}
      </dl>

      <div className={s.revenue}>
        <p className={s.revenueLine}>
          Revenue <strong>{fmtPrice(score.revenue_cents)}</strong> of the fan&apos;s {fmtPrice(score.fan_budget_cents)} budget
          {share !== null && <span className={s.muted}> ({share}%)</span>}
        </p>
        <p className={s.method}>
          Language: {METHOD.language[score.method.language] ?? score.method.language} · Sales:{" "}
          {METHOD.sales[score.method.sales] ?? score.method.sales}
        </p>
      </div>

      {score.stats && (
        <section aria-label="Chat stats" className={s.statsSec}>
          <h3 className={s.reportH3}>The chat in numbers</h3>
          <dl className={s.statGrid}>
            <div><dt>Messages sent</dt><dd>{score.stats.messages_sent}</dd></div>
            <div><dt>Words per message</dt><dd>{Math.round(score.stats.avg_words * 10) / 10}</dd></div>
            <div><dt>Questions asked</dt><dd>{score.stats.questions_asked}</dd></div>
            <div><dt>PPVs unlocked</dt><dd>{score.stats.ppvs_unlocked} of {score.stats.ppvs_sent}</dd></div>
            <div><dt>Offered</dt><dd>{fmtPrice(score.stats.offered_cents)}</dd></div>
            <div><dt>Earned</dt><dd>{fmtPrice(score.stats.revenue_cents)}</dd></div>
            <div><dt>Free media sent</dt><dd>{score.stats.free_media_sent}</dd></div>
            <div><dt>Longest message</dt><dd>{score.stats.longest_bubble_words} words</dd></div>
          </dl>
        </section>
      )}

      {score.timeline && score.timeline.length > 0 && (
        <details className={s.timelineSec}>
          <summary className={s.reportH3}>Turn by turn <span className={s.muted}>({score.timeline.length})</span></summary>
          <ol className={s.timeline}>
            {score.timeline.map((t) => (
              <li key={t.turn}>
                <button type="button" className={s.turn} onClick={() => onJump(t.message_ids)}>
                  <span className={s.turnHead}>
                    <span className={cn(s.dot, s[`dot_${t.verdict === "good" ? "good" : t.verdict === "miss" ? "major" : "minor"}`])} aria-hidden />
                    Turn {t.turn} · {MOVE[t.her_move] ?? t.her_move}
                    <span className={s.turnHeat}>heat {t.heat} · ready {t.readiness}</span>
                  </span>
                  {t.fan_said && <span className={s.turnFan}>He said: “{t.fan_said}”</span>}
                  <span className={s.turnWhy}>{t.why}</span>
                  {t.ppv_outcomes.map((p) => (
                    <span key={String(p.message_id)} className={s.turnPpv}>PPV {fmtPrice(p.price_cents)}: {p.outcome}</span>
                  ))}
                </button>
              </li>
            ))}
          </ol>
        </details>
      )}

      <section aria-label="Feedback" className={s.feedbackSec}>
        <h2 className={s.sideTitle}>Feedback</h2>
        {score.feedback.length === 0 ? <p className={s.sideEmpty}>Nothing to flag. Clean chat.</p> : (
          <ul className={s.feedback}>
            {score.feedback.map((f, i) => {
              const quoted = f.message_id != null ? byId.get(String(f.message_id)) : undefined;
              const body = (
                <>
                  <span className={s.fbHead}>
                    <span className={cn(s.dot, s[`dot_${f.severity}`])} aria-hidden />
                    <span className={s.fbMeta}>{CATEGORY_NAME[f.category] ?? f.category} · {SEVERITY[f.severity]}</span>
                  </span>
                  <span className={s.fbText}>{f.text}</span>
                  {quoted && (
                    <span className={s.fbQuote}>
                      {quoted.text || (quoted.price_cents ? `PPV ${fmtPrice(quoted.price_cents)}` : `${quoted.media.length} media`)}
                    </span>
                  )}
                </>
              );
              return (
                <li key={i}>
                  {f.message_id != null ? (
                    <button type="button" className={s.fb} onClick={() => onJump(f.evidence_ids?.length ? f.evidence_ids : [f.message_id!])}
                      title="Show this message in the chat">
                      {body}
                    </button>
                  ) : <div className={s.fb}>{body}</div>}
                </li>
              );
            })}
          </ul>
        )}
      </section>
      </>)}
    </div>
  );
}
