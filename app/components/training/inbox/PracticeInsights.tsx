"use client";


import { Activity, Award, NotebookPen, X } from "lucide-react";

import { InsightsBlock, InsightsRow, RULE, TAB_ICON } from "@/components/chat/FanDrawerParts";
import { fmtPrice } from "@/lib/format";
import { MP } from "@/lib/messagesPro";
import type { Catalog, Msg, Score, SendBody } from "@/lib/training";
import { cn } from "@/lib/utils";
import { TrainingReport } from "../TrainingReport";
import { PracticeMood } from "./PracticeMood";
import { PracticeNotes } from "./PracticeNotes";
import s from "../training.module.css";
import { blockSequence, cardPrefill, scriptLinePayload, traineePpvs } from "../trainingChatState";

export type PracticeTab = "insights" | "sales" | "scripts" | "score" | "notes" | "mood";

const TITLE: Record<PracticeTab, string> = { insights: "Fan insights", sales: "Sales", scripts: "Scripts", score: "Score", notes: "Notes", mood: "Mood" };
const ICON: Record<PracticeTab, React.ReactNode> = {
  insights: TAB_ICON.insights,
  sales: TAB_ICON.sales,
  scripts: (
    <svg aria-hidden viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" className={MP.insights.tabIcon}>
      <path d="M6 3h12a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2z" /><path d="M8 8h8M8 12h8M8 16h5" />
    </svg>
  ),
  score: <Award aria-hidden strokeWidth={1.7} className={MP.insights.tabIcon} />,
  notes: <NotebookPen aria-hidden strokeWidth={1.7} className={MP.insights.tabIcon} />,
  mood: <Activity aria-hidden strokeWidth={1.7} className={MP.insights.tabIcon} />,
};
const PPV_STATE: Record<string, string> = { unlocked: "unlocked", ignored: "ignored", disputed: "disputed", locked: "not opened" };
const WAIT: Record<string, string> = { his_reply: "Waits for his reply", purchase: "Waits for the purchase" };

export interface PracticeFacts {
  fan: string;
  fanType: string;
  fanBlurb?: string;
  scenario: string;
  goal?: string;
  difficulty?: string;
  persona: { name: string; bio: string };
}

export function PracticeInsights({ tab, setTab, onClose, facts, messages, catalog, score, scored, scriptQuery,
  onLine, onCard, onSequence, onJump, notesFor, watching, noScripts, showMood, hintsUsed, phoneVisible, onScriptQuery }: {
  tab: PracticeTab;
  setTab: (t: PracticeTab) => void;
  onClose: () => void;
  facts: PracticeFacts;
  messages: Msg[];
  catalog: Catalog | undefined;
  score: Score | null;
  scored: boolean;
  scriptQuery: string;
  onLine: (body: SendBody) => void;
  onCard: (prefill: NonNullable<ReturnType<typeof cardPrefill>>) => void;
  onSequence?: (bodies: SendBody[]) => void;
  onJump: (ids: (number | string)[]) => void;
  notesFor?: string;
  watching?: boolean;
  noScripts?: boolean;
  showMood?: boolean;
  hintsUsed?: number;
  phoneVisible: boolean;
  onScriptQuery?: (q: string) => void;
}) {
  const tabs: PracticeTab[] = [
    "insights", "sales", ...(scored ? ["score" as const] : watching || noScripts ? [] : ["scripts" as const]), ...(showMood ? ["mood" as const] : []), ...(notesFor ? ["notes" as const] : []),
  ];
  const ppvs = traineePpvs(messages);
  const sold = ppvs.filter((m) => m.ppv_status === "unlocked");
  const soldCents = sold.reduce((n, m) => n + m.price_cents, 0);
  return (
    <aside aria-label={TITLE[tab]} data-mp-pane="insights"
      className={cn(MP.panes.insights, phoneVisible ? "flex" : "hidden lg:flex", "shrink-0 flex-col h-full bg-[var(--inf-insights,var(--color-panel))] border-[var(--inf-rule,var(--color-border))]")}>
      <header className={cn(MP.insights.head, MP.ours.FanDrawer.head, "flex items-center")}>
        <h2 className="flex-1 min-w-0 truncate leading-6">{TITLE[tab]}</h2>
        <button type="button" onClick={onClose} aria-label="Close Fan insights" title="Close"
          className="grid place-items-center w-6 h-6 rounded-md text-fg-dim hover:text-fg">
          <X aria-hidden className="size-4" />
        </button>
      </header>

      <div role="tabpanel" className={cn(MP.insights.body, "flex-1 min-h-0 overflow-y-auto flex flex-col")}>
        {tab === "insights" && (
          <>
            <InsightsBlock title="Practice">
              <dl>
                <InsightsRow term="Scenario" value={facts.scenario} />
                <InsightsRow term="Fan type" value={facts.fanType} />
                {facts.difficulty && <InsightsRow term="Difficulty" value={facts.difficulty} />}
              </dl>
              {facts.goal && (
                <>
                  <div className={RULE} />
                  <p className={cn(MP.insights.metricKey, "text-fg-dim")}>{facts.goal}</p>
                </>
              )}
            </InsightsBlock>
            <InsightsBlock title={`About ${facts.fan}`}>
              <p className={cn(MP.insights.metricPlain, "text-fg-dim")}>{facts.fanBlurb || facts.fanType}</p>
            </InsightsBlock>
            <InsightsBlock title={`You’re chatting as ${facts.persona.name}`}>
              <div className="flex flex-col gap-2">
                {facts.persona.bio.split("\n\n").map((p) => (
                  <p key={p} className={cn(MP.insights.metricPlain, "text-fg-dim")}>{p}</p>
                ))}
              </div>
            </InsightsBlock>
          </>
        )}

        {tab === "sales" && (
          <InsightsBlock title="Simulated sales" lead={(
            <dl className={cn(MP.insights.spendTop, "grid grid-cols-2")}>
              <div>
                <dt className={cn(MP.insights.spendLabel, "text-fg-dim")}>Total earned</dt>
                <dd className={MP.insights.spendBig}>{fmtPrice(soldCents)}</dd>
              </div>
              <div className={cn(MP.insights.spendSplit, "border-border")}>
                <dt className={cn(MP.insights.spendLabel, "text-fg-dim")}>PPVs unlocked</dt>
                <dd className={MP.insights.spendSub}>{sold.length} of {ppvs.length}</dd>
              </div>
            </dl>
          )}>
            <div className={RULE} />
            {ppvs.length === 0 ? (
              <p className={cn(MP.insights.metricPlain, "text-fg-dim")}>No PPVs sent yet.</p>
            ) : (
              <ul aria-label="Your PPVs">
                {ppvs.map((m) => (
                  <li key={m.id} className={cn(MP.insights.metric, "flex items-center justify-between")}>
                    <span className={MP.insights.metricValue}>{fmtPrice(m.price_cents)}</span>
                    <span className={cn(MP.insights.metricKey,
                      m.ppv_status === "unlocked" ? "text-ok" : m.ppv_status === "ignored" || m.ppv_status === "disputed" ? "text-err" : "text-fg-dim")}>
                      {PPV_STATE[m.ppv_status ?? "locked"] ?? m.ppv_status}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </InsightsBlock>
        )}

        {tab === "scripts" && catalog && (
          <div className={cn(s.root, s.mpPane)}>
            <Scripts catalog={catalog} query={scriptQuery} onQuery={onScriptQuery} onLine={onLine} onCard={onCard} onSequence={onSequence} />
          </div>
        )}

        {tab === "mood" && showMood && <PracticeMood messages={messages} onJump={onJump} />}

        {tab === "notes" && notesFor && <PracticeNotes sessionId={notesFor} messages={messages} onJump={onJump} />}

        {tab === "score" && score && (
          <div data-tour="report" className={cn(s.root, s.mpPane)}>
            {!!hintsUsed && (
              <p className={s.sideHint}>{hintsUsed} {hintsUsed === 1 ? "hint" : "hints"} used in this chat.</p>
            )}
            <TrainingReport score={score} goal={facts.goal} messages={messages} onJump={onJump} locked={!!catalog?.demo?.on} />
          </div>
        )}
      </div>

      <div role="tablist" aria-label="Fan insights tabs" className={cn(MP.insights.tabs, "flex shrink-0")}>
        {tabs.map((t) => (
          <button key={t} type="button" role="tab" aria-selected={tab === t} onClick={() => setTab(t)}
            className={cn(MP.insights.tab, "flex-1 flex flex-col items-center",
              tab === t ? "bg-[var(--inf-card,var(--color-bg-elev-1))] text-[var(--inf-insights-tab-on,var(--color-fg))]"
                : "text-[var(--inf-insights-tab-off,var(--color-fg-dim))] hover:text-fg")}>
            {ICON[t]}
            {TITLE[t] === "Fan insights" ? "Insights" : TITLE[t]}
          </button>
        ))}
      </div>
    </aside>
  );
}

function Scripts({ catalog, query, onQuery, onLine, onCard, onSequence }: {
  catalog: Catalog;
  query: string;
  onQuery?: (q: string) => void;
  onLine: (body: SendBody) => void;
  onCard: (prefill: NonNullable<ReturnType<typeof cardPrefill>>) => void;
  onSequence?: (bodies: SendBody[]) => void;
}) {
  const q = query.trim().toLowerCase();
  const hit = (t: string) => !q || t.toLowerCase().includes(q);
  const scripts = catalog.scripts.filter((sc) => hit(sc.id.replace(/_/g, " ")) || sc.blocks.some((b) => b.say.some((l) => hit(l.text))));
  const search = onQuery && (
    <input type="search" aria-label="Search scripts" autoFocus value={query} placeholder="Search scripts"
      onChange={(e) => onQuery(e.target.value)}
      className="mb-2 h-9 w-full rounded-md border border-border bg-bg px-3 text-sm text-fg placeholder:text-muted focus:outline-none focus:border-accent" />
  );
  if (scripts.length === 0) return <>{search}<p className={s.sideEmpty}>{q ? `No scripts match “${query.trim()}”.` : "No scripts yet."}</p></>;
  return (
    <div className={s.scriptsOf}>
      {search}
      <p className={s.sideHint}>Click a line to send it. A card opens the PPV sheet, ready to send.</p>
      {scripts.map((sc) => (
        <section key={sc.id} aria-label={`Script ${sc.id}`} className={s.script}>
          <h3 className={s.scriptName}>{sc.id.replace(/_/g, " ")}</h3>
          <ol className={s.blocks}>
            {sc.blocks.map((b) => {
              const prefill = cardPrefill(sc.id, b);
              return (
                <li key={b.n} className={s.block}>
                  <p className={s.blockHead}>
                    <span className={s.blockNum}>{b.n}</span>
                    {b.wait ? WAIT[b.wait] ?? b.wait : "Block"}
                    {onSequence && b.say.length + (b.card ? 1 : 0) > 1 && (
                      <button type="button" className={s.seqBtn} onClick={() => onSequence(blockSequence(sc.id, b))}
                        aria-label={`Send block ${b.n} in order`}>Send all in order</button>
                    )}
                  </p>
                  <ul className={s.blockLines}>
                    {b.say.map((line, i) => (
                      <li key={i}>
                        <button type="button" className={s.scriptLine} onClick={() => onLine(scriptLinePayload(sc.id, b, line))}>
                          <span>{line.text}</span>
                          {!!line.free_media?.length && <span className={s.freeTag}>+ free photo</span>}
                        </button>
                      </li>
                    ))}
                  </ul>
                  {prefill && b.card && (
                    <button type="button" className={s.cardBtn} onClick={() => onCard(prefill)}
                      aria-label={`PPV ${fmtPrice(b.card.price_cents)}: ${b.card.media.length} media, ${b.card.caption}`}>
                      <span className={s.cardText}>
                        <span className={s.cardTitle}>PPV · {fmtPrice(b.card.price_cents)}{b.card.media.length > 1 ? ` · bundle of ${b.card.media.length}` : ""}</span>
                        <span className={s.cardCaption}>{b.card.caption}</span>
                        {b.card.content_note && <span className={s.cardNote}>{b.card.content_note}</span>}
                      </span>
                    </button>
                  )}
                </li>
              );
            })}
          </ol>
        </section>
      ))}
    </div>
  );
}
