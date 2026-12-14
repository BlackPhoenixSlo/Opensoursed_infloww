"use client";


import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import {
  AlertTriangle, Ban, BellOff, BookOpen, Check, ChevronRight, EyeOff, Flame, Gem, Hourglass, MessagesSquare, MoonStar,
  PlayCircle, Receipt, ShieldAlert, ShieldQuestion, Sparkles, Tag, TrendingUp, type LucideIcon,
} from "lucide-react";
import { useReducer, useState } from "react";

import {
  useCreateTrainingSession, useTrainingCatalog, useTrainingSessions, useTrainingTeam, type Catalog, type Option, type SessionFilters,
} from "@/lib/training";
import { fmtPrice } from "@/lib/format";
import { cn } from "@/lib/utils";
import type { FanForm, ScenarioForm } from "./builderForm";
import { Dial, Presets } from "./Dials";
import { FanEditor, ScenarioEditor } from "./LibraryEditors";
import TrainingChat from "./TrainingChat.tsx";   // the extension: "./TrainingChat" finds trainingChat.ts on a case-insensitive disk
import { DemoBanner } from "./DemoBanner";
import { ResultsFilters } from "./TrainerTools";
import { ChatterView } from "./ChatterView";
import { PracticeHome } from "./Practice";
import { HiringPanel, RealReviewView, ShiftSummaryView, YourHiringTest } from "./StandOut";
import { TeamReport } from "./TeamReport";
import TrainingGuide from "./TrainingGuide";
import { replayTutorial, TrainingTutorial } from "./Tutorial";
import { buildCreatePayload, effectiveForm, INITIAL_NEW_SESSION, newSessionReducer } from "./newSessionForm";
import { band, timeLabel } from "./thread";
import s from "./training.module.css";

export default function TrainingPage() {
  const catalog = useTrainingCatalog().data;
  return <><TrainingView />{catalog && <TrainingTutorial trainer={catalog.me.role !== "trainee"} />}</>;
}

function TrainingView() {
  const params = useSearchParams();
  const sessionId = params.get("session");
  const chatter = params.get("chatter");
  const shift = params.get("shift");
  if (sessionId) return <TrainingChat key={sessionId} sessionId={sessionId} />;
  if (chatter) return <div className={s.root}><ChatterView key={chatter} chatterKey={chatter} /></div>;
  if (shift) return <div className={s.root}><ShiftSummaryView key={shift} shiftId={shift} /></div>;
  if (params.get("review") !== null) return <div className={s.root}><RealReviewView /></div>;
  if (params.get("guide") !== null) return <div className={s.root}><TrainingGuide section={params.get("guide") || "overview"} /></div>;
  return <div className={s.root}><TrainingHome /></div>;
}

const ICONS: Record<string, LucideIcon> = {
  objections: ShieldAlert, ppv_unopened: EyeOff, already_paid: Receipt, custom_pricing: Sparkles,
  scam_refund: AlertTriangle, reject_mid_script: Ban, quiet_return: MoonStar, upsell_spot: TrendingUp,
  chat_going_wrong: Flame, open: MessagesSquare,
  bargain_hunter: Tag, time_waster: Hourglass, suspicious: ShieldQuestion, big_spender: Gem, goes_quiet: BellOff,
};

const labelOf = (opts: { id: string; label: string }[] | undefined, id: string) => opts?.find((o) => o.id === id)?.label ?? id;

const FEATURED = 6;

function Choices({ legend, sub, step, name, options, value, onChange, onNew, onEdit }: {
  legend: string;
  sub: string;
  step: number;
  name: string;
  options: Option[];
  value: string;
  onChange: (id: string) => void;
  onNew?: () => void;
  onEdit?: (o: Option) => void;
}) {
  const [all, setAll] = useState(false);
  const featured = options.slice(0, FEATURED);
  const picked = options.find((o) => o.id === value);
  const visible = all || options.length <= FEATURED + 1 ? options
    : picked && !featured.includes(picked) ? [...featured, picked] : featured;
  return (
    <fieldset className={s.step}>
      <div className={s.stepHead}>
        <legend className={s.stepTitle}><span className={s.stepNum}>{step}</span>{legend}</legend>
        {onNew && <button type="button" className={cn(s.btn, s.btnGrey, s.btnSm)} onClick={onNew}>New {legend}</button>}
      </div>
      <p className={s.stepSub}>{sub}</p>
      <div role="radiogroup" aria-label={legend} className={s.choices}>
        {visible.map((o) => {
          const Icon = ICONS[o.id] ?? (o.custom ? Sparkles : MessagesSquare);
          const on = value === o.id;
          return (
            <div key={o.id} className={s.choiceWrap}>
              <label className={cn(s.choice, on && s.choiceOn)}>
                <input type="radio" name={name} value={o.id} checked={on} onChange={() => onChange(o.id)} className={s.srOnly} />
                <span className={s.choiceIcon} aria-hidden><Icon /></span>
                <span className={s.choiceText}>
                  <span className={s.choiceLabel}>{o.label}{o.custom && <span className={s.customTag}>Custom</span>}</span>
                  {o.blurb && <span className={s.choiceBlurb}>{o.blurb}</span>}
                </span>
                <span className={s.choiceCheck} aria-hidden>{on && <Check />}</span>
              </label>
              {o.custom && !o.real && !o.id.startsWith("custom_rf_") && onEdit && (o.fan || o.scenario) && (
                <button type="button" className={s.choiceEdit} onClick={() => onEdit(o)} aria-label={`Edit ${o.label}`}>Edit</button>
              )}
            </div>
          );
        })}
      </div>
      {options.length > FEATURED + 1 && (
        <button type="button" className={s.showAll} onClick={() => setAll((v) => !v)} aria-expanded={all}>
          {all ? "Show fewer" : `Show all ${options.length} ${legend === "Scenario" ? "scenarios" : "fan types"}`}
        </button>
      )}
    </fieldset>
  );
}

type Tab = "practice" | "team" | "hiring";
const TABS: { id: Tab; label: string }[] = [{ id: "practice", label: "Practice" }, { id: "team", label: "Team" }, { id: "hiring", label: "Hiring" }];

function TrainingHome() {
  const params = useSearchParams();
  const catalogQ = useTrainingCatalog();
  const sessionsQ = useTrainingSessions();
  const catalog = catalogQ.data;
  const trainer = !!catalog && catalog.me.role !== "trainee";
  const full = trainer && !catalog?.demo?.on;
  const paid = !!catalog && !catalog.demo?.on;
  const asked = params.get("tab") as Tab | null;
  const tab: Tab = full && asked && TABS.some((t) => t.id === asked) ? asked : "practice";
  const demo = catalog?.demo?.on ? catalog.demo : null;
  const mine = (sessionsQ.data ?? []).filter((r) => r.mine !== false);

  return (
    <div className={s.page}>
      {demo && <DemoBanner cap={demo.msg_cap} className="mb-10" />}
      <div className={s.homeBar}>
        {full ? (
          <nav className={s.tabs} aria-label="Training">
            {TABS.map((t) => (
              <Link key={t.id} href={t.id === "practice" ? "/training" : `/training?tab=${t.id}`} aria-current={tab === t.id ? "page" : undefined}
                className={cn(s.tab, tab === t.id && s.tabOn)}>{t.label}</Link>
            ))}
          </nav>
        ) : <p className={s.eyebrow}>Chatter training{demo && " · Demo preview"}</p>}
        <span className={s.homeLinks}>
          {paid && catalog.me.key && <Link href={`/training?chatter=${encodeURIComponent(catalog.me.key)}`} className={s.continueGo}>Your progress<ChevronRight aria-hidden /></Link>}
          <button type="button" className={cn(s.btn, s.btnBlue, s.btnSm)}
            onClick={() => replayTutorial(tab === "practice" ? "chatter" : tab)}><PlayCircle aria-hidden />Show me how</button>
          <Link href="/training?guide" className={s.continueGo}><BookOpen aria-hidden />Written guide</Link>
        </span>
      </div>

      {catalogQ.isError ? (
        <div className={s.inlineAlert} role="alert">
          <span>Training couldn’t load. {catalogQ.error.message}</span>
          <button type="button" className={cn(s.btn, s.btnGrey, s.btnSm)} onClick={() => void catalogQ.refetch()}>Try Again</button>
        </div>
      ) : !catalog ? (
        <p role="status" className={s.loadingLine}><span className={s.spinner} aria-hidden />Loading…</p>
      ) : tab === "team" ? (
        <TeamTab catalog={catalog} />
      ) : tab === "hiring" ? (
        <HiringPanel owner={catalog.me.role === "owner"} />
      ) : (
        <>
          {paid && !trainer && <YourHiringTest />}
          <PracticeHome catalog={catalog} mine={mine} paid={paid} />
          {trainer && <OwnPicker catalog={catalog} paid={paid} />}
          {!full && <ChatList catalog={catalog} full={false} trainer={trainer} />}
        </>
      )}
    </div>
  );
}

function TeamTab({ catalog }: { catalog: Catalog }) {
  const teamQ = useTrainingTeam(true);
  return (
    <div className="flex flex-col gap-10">
      <p className="m-0 flex flex-wrap gap-5">
        <Link href="/training?review" className={s.continueGo}>Coach a real chat<ChevronRight aria-hidden /></Link>
      </p>
      {teamQ.data && <TeamReport team={teamQ.data} catalog={catalog} owner={catalog.me.role === "owner"} />}
      <ChatList catalog={catalog} full trainer />
    </div>
  );
}

function ChatList({ catalog, full, trainer }: { catalog: Catalog; full: boolean; trainer: boolean }) {
  const [filters, setFilters] = useState<SessionFilters>({});
  const [showAllChats, setShowAllChats] = useState(false);
  const teamQ = useTrainingTeam(full);
  const resultsQ = useTrainingSessions(full ? filters : {});
  const nameOf = (key?: string | null) => (Array.isArray(teamQ.data?.people) ? teamQ.data.people : []).find((p) => p.key === key)?.name;
  return (
    <section className={cn(s.panel, s.recent, "mt-10")} aria-labelledby="training-list">
      <h2 id="training-list" className={s.panelTitle}>{full ? "Results" : trainer ? "All practice chats" : "Your practice chats"}</h2>
      {full && <ResultsFilters catalog={catalog} team={teamQ.data} value={filters} onChange={setFilters} />}
      {resultsQ.isError ? (
        <div className={s.inlineAlert} role="alert">
          <span>{resultsQ.error.message}</span>
          <button type="button" className={cn(s.btn, s.btnGrey, s.btnSm)} onClick={() => void resultsQ.refetch()}>Try Again</button>
        </div>
      ) : !resultsQ.data ? (
        <p role="status" className={s.loadingLine}><span className={s.spinner} aria-hidden />Loading…</p>
      ) : resultsQ.data.length === 0 ? (
        <div className={s.empty}>
          <MessagesSquare aria-hidden />
          <p className={s.emptyTitle}>{full && Object.keys(filters).length ? "No chats match" : "No practice chats yet"}</p>
          <p className={s.emptyText}>{full && Object.keys(filters).length ? "Try clearing a filter." : "Press Start practice, or pick a fan, to start your first chat."}</p>
        </div>
      ) : (
        <ul className={s.sessions} aria-label="Practice chats">
          {resultsQ.data.slice(0, showAllChats ? undefined : 6).map((r) => {
            const Icon = ICONS[r.scenario] ?? MessagesSquare;
            return (
              <li key={r.id}>
                <Link href={`/training?session=${encodeURIComponent(String(r.id))}`} className={s.sessionRow}>
                  <span className={s.sessionIcon} aria-hidden><Icon /></span>
                  <span className={s.sessionText}>
                    <span className={s.sessionTitle}>{r.scenario_label ?? labelOf(catalog?.scenarios, r.scenario)}</span>
                    <span className={s.sessionMeta}>
                      {trainer && <>{r.trainee}{full && r.supervisor_key && nameOf(r.supervisor_key) ? ` (${nameOf(r.supervisor_key)})` : ""} · </>}
                      {r.fan_label ?? labelOf(catalog?.fan_types, r.fan_type)} · {timeLabel(r.created_at)}
                    </span>
                  </span>
                  {full && !!r.note_count && (
                    <span className={s.noteBadge} aria-label={`${r.note_count} notes`}>{r.note_count} {r.note_count === 1 ? "note" : "notes"}</span>
                  )}
                  {r.score_total != null ? (
                    <span className={cn(s.scoreBadge, s[`band_${band(r.score_total)}`])} aria-label={`Score ${r.score_total}`}>
                      {r.score_total}
                    </span>
                  ) : (
                    full && r.mine === false && r.status === "active"
                      ? <span className={s.watchTag}>Watch live</span>
                      : <span className={s.liveTag}>{r.status === "active" ? "In progress" : r.status}</span>
                  )}
                  <ChevronRight className={s.rowChevron} aria-hidden />
                </Link>
              </li>
            );
          })}
        </ul>
      )}
      {(resultsQ.data?.length ?? 0) > 6 && (
        <button type="button" className={s.showAll} onClick={() => setShowAllChats((v) => !v)}>
          {showAllChats ? "Show fewer" : `Show all ${resultsQ.data!.length} chats`}
        </button>
      )}
    </section>
  );
}

function OwnPicker({ catalog, paid }: { catalog: Catalog; paid: boolean }) {
  const router = useRouter();
  const create = useCreateTrainingSession();
  const [form, dispatch] = useReducer(newSessionReducer, INITIAL_NEW_SESSION);
  const shown = effectiveForm(form, catalog);
  const payload = buildCreatePayload(form, catalog, paid);
  const [customize, setCustomize] = useState(false);
  const [editing, setEditing] = useState<null | { kind: "fan"; fan?: FanForm } | { kind: "scenario"; scenario?: ScenarioForm }>(null);
  const start = () => {
    if (!payload) return;
    create.mutate(payload, { onSuccess: (r) => router.push(`/training?session=${encodeURIComponent(String(r.id))}`) });
  };
  return (
    <details className={cn(s.panel, s.ownPicker, "mt-10")}>
      <summary className={s.ownSummary}>
        <span id="training-new" className={s.panelTitle}>Build your own practice chat</span>
        <span className={s.ownHint}>For trainers: any scenario, fan and difficulty, or make your own.</span>
      </summary>
      <form className="mt-6" onSubmit={(e) => { e.preventDefault(); start(); }}>
        <Choices legend="Scenario" sub="The situation you’ll practice." step={1} name="scenario"
          options={catalog.scenarios} value={shown.scenario}
          onChange={(id) => {
            dispatch({ type: "scenario", id });
            const fanOf = catalog.scenarios.find((x) => x.id === id)?.scenario?.fan_type;
            if (fanOf) dispatch({ type: "fanType", id: fanOf });
          }}
          onNew={() => setEditing({ kind: "scenario" })}
          onEdit={(o) => setEditing({ kind: "scenario", scenario: o.scenario })} />
        <Choices legend="Fan Type" sub="Who you’ll be talking to." step={2} name="fan_type"
          options={catalog.fan_types} value={shown.fanType}
          onChange={(id) => dispatch({ type: "fanType", id })}
          onNew={() => setEditing({ kind: "fan" })}
          onEdit={(o) => setEditing({ kind: "fan", fan: o.fan })} />
        <fieldset className={s.step}>
          <div className={s.stepHead}>
            <legend className={s.stepTitle}><span className={s.stepNum}>3</span>Difficulty</legend>
            <button type="button" className={cn(s.btn, s.btnGrey, s.btnSm)} aria-expanded={customize}
              onClick={() => setCustomize((v) => !v)}>{customize ? "Hide Dials" : "Customize"}</button>
          </div>
          <p className={s.stepSub}>How hard he is to sell to. Presets set all eight dials; Customize tunes each one.</p>
          {catalog.presets?.length ? (
            <Presets presets={catalog.presets} value={shown.preset}
              onPick={(pr) => dispatch({ type: "preset", id: pr.id, values: pr.values })} />
          ) : null}
          {(customize || !catalog.presets?.length) && (
            <div className={s.segList}>
              {catalog.sliders.map((sl) => (
                <Dial key={sl.id} slider={sl} value={shown.difficulty[sl.id]}
                  onChange={(v) => dispatch({ type: "slider", id: sl.id, value: v })} />
              ))}
            </div>
          )}
        </fieldset>
        {paid && (
          <label className={cn(s.filterCheck, "mb-4")}>
            <input type="checkbox" checked={form.meterHidden} onChange={(e) => dispatch({ type: "meterHidden", value: e.target.checked })} />
            Hide the mood meter in this chat (harder: read him yourself)
          </label>
        )}
        <div className={s.startBar}>
          <p className={s.summary}>
            <strong>{labelOf(catalog.scenarios, shown.scenario)}</strong>
            <span> with a {labelOf(catalog.fan_types, shown.fanType).toLowerCase()} · </span>
            <span>{catalog.presets?.find((pr) => pr.id === shown.preset)?.label ?? "Custom"} difficulty</span>
            {(() => {
              const t = catalog.scenarios.find((x) => x.id === shown.scenario);
              return t?.real && typeof t.target_cents === "number"
                ? <span className={s.beatTarget}> · Beat the real chatter: {fmtPrice(t.target_cents)}</span> : null;
            })()}
          </p>
          <button type="submit" className={cn(s.btn, s.btnBlue, s.btnLg)} disabled={!payload || create.isPending}>
            {create.isPending ? "Starting…" : "Start Chat"}
          </button>
        </div>
        {create.error && <p role="alert" className={s.alertText}>{create.error.message}</p>}
      </form>
      {editing && <Editors catalog={catalog} editing={editing} onClose={() => setEditing(null)} />}
    </details>
  );
}

function Editors({ catalog, editing, onClose }: {
  catalog: Catalog;
  editing: { kind: "fan"; fan?: FanForm } | { kind: "scenario"; scenario?: ScenarioForm };
  onClose: () => void;
}) {
  return editing.kind === "fan"
    ? <FanEditor catalog={catalog} initial={editing.fan} onClose={onClose} />
    : <ScenarioEditor catalog={catalog} initial={editing.scenario} onClose={onClose} />;
}
