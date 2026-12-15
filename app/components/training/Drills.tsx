"use client";


import Link from "next/link";
import { useRouter } from "next/navigation";
import { ChevronRight, ClipboardCheck } from "lucide-react";
import { useReducer } from "react";

import { IfModal } from "@/components/ui/infloww";
import {
  useAssign, useAssignments, useCreateTrainingSession, type Assignment, type Catalog,
} from "@/lib/training";
import { cn } from "@/lib/utils";
import s from "./training.module.css";
import { buildAssignPayload, buildLivePayload, drillFormReducer, drillStart } from "./drillForm";
import { tutorialEvent } from "./Tutorial";

const optKey = (scenario: string, fanType: string | null | undefined) => `${scenario}\0${fanType ?? ""}`;

export function SituationSelect({ catalog, value, fanType, onChange, label }: {
  catalog: Catalog; value: string; fanType?: string | null; label: string; onChange: (scenario: string, fanType: string | null) => void;
}) {
  const own = catalog.scenarios.filter((o) => o.custom && !o.real && !o.id.startsWith("custom_rf_"));
  const all = [...(catalog.situations ?? []).flatMap((x) => x.options), ...own.map((o) => ({ scenario: o.id, fan_type: o.scenario?.fan_type ?? null }))];
  const selected = all.find((x) => x.scenario === value && (fanType == null || x.fan_type === fanType))
    ?? all.find((x) => x.scenario === value);
  const current = selected ? optKey(selected.scenario, selected.fan_type) : optKey(value, fanType);
  return (
    <label className={s.editorField}>
      <span className={s.editorLabel}>{label}</span>
      <select aria-label={label} className={s.filterSelect} value={current}
        onChange={(e) => {
          const [sc, ft] = e.target.value.split("\0");
          const o = all.find((x) => optKey(x.scenario, x.fan_type) === e.target.value);
          onChange(o?.scenario ?? sc, o?.fan_type ?? (ft || null));
        }}>
        {(catalog.situations ?? []).map((x) => (
          <optgroup key={x.id} label={x.label}>
            {x.options.map((o) => (
              <option key={optKey(o.scenario, o.fan_type)} value={optKey(o.scenario, o.fan_type)}>
                {o.real ? o.label : `${x.label} (practice fan)`}
              </option>
            ))}
          </optgroup>
        ))}
        {own.length > 0 && (
          <optgroup label="Your own">
            {own.map((o) => (
              <option key={o.id} value={optKey(o.id, o.scenario?.fan_type ?? null)}>{o.label}</option>
            ))}
          </optgroup>
        )}
      </select>
    </label>
  );
}

const STATUS: Record<Assignment["status"], string> = { assigned: "To do", started: "In progress", done: "Done" };

export function YourDrills() {
  const router = useRouter();
  const q = useAssignments(true);
  const create = useCreateTrainingSession();
  const open = (q.data ?? []).filter((a) => a.status !== "done");
  if (!open.length) return null;
  const start = (a: Assignment) => {
    if (a.status === "started" && a.session_id) {
      router.push(`/training?session=${a.session_id}`);
      return;
    }
    create.mutate({ assignment: a.id }, { onSuccess: (r) => router.push(`/training?session=${encodeURIComponent(String(r.id))}`) });
  };
  return (
    <section className={s.continue} aria-labelledby="training-drills">
      <h2 id="training-drills" className={s.sectionTitle}>From your trainer</h2>
      <ul className={s.continueList}>
        {open.map((a) => (
          <li key={a.id}>
            <button type="button" className={cn(s.continueCard, s.drillCard)} onClick={() => start(a)} disabled={create.isPending}>
              <span className={s.continueTitle}>{a.recheck_of ? "Recheck: " : ""}{a.scenario_label}</span>
              <span className={s.continueMeta}>{a.meter_hidden ? "No mood meter" : "Mood meter on"}{a.note ? ` · ${a.note}` : ""}</span>
              <span className={s.continueFoot}>
                {STATUS[a.status]}
                <span className={s.continueGo}>{a.status === "started" ? "Resume" : "Start"}<ChevronRight aria-hidden /></span>
              </span>
            </button>
          </li>
        ))}
      </ul>
      {create.error && <p role="alert" className={s.alertText}>{create.error.message}</p>}
    </section>
  );
}

export function DrillList({ trainee, onRecheck }: { trainee: string; onRecheck?: (a: Assignment) => void }) {
  const q = useAssignments(true, trainee);
  const rows = q.data ?? [];
  if (!rows.length) return <p className={s.emptyText}>No drills yet.</p>;
  return (
    <ul className={s.teamList} aria-label="Drills">
      {rows.map((a) => (
        <li key={a.id} className={s.teamRow}>
          <span className={s.teamName}>
            <ClipboardCheck aria-hidden className="size-4 text-[var(--ink-3)]" />
            {a.recheck_of ? "Recheck: " : ""}{a.scenario_label}
            <span className={s.teamRole}>{a.meter_hidden ? "no meter" : "meter on"} · {STATUS[a.status]}</span>
          </span>
          <span className="flex items-center gap-2">
            {a.recheck_of_score != null && <span className={s.teamRole}>first try {a.recheck_of_score}</span>}
            {a.score_total != null && (
              a.session_id
                ? <Link href={`/training?session=${a.session_id}`} className={s.noteBadge}>Score {a.score_total}</Link>
                : <span className={s.noteBadge}>Score {a.score_total}</span>
            )}
            {onRecheck && a.status === "done" && (
              <button type="button" className={cn(s.btn, s.btnGrey, s.btnSm)} onClick={() => onRecheck(a)}>Recheck</button>
            )}
          </span>
        </li>
      ))}
    </ul>
  );
}

export function AssignDrill({ catalog, trainee, recheck, onClose }: {
  catalog: Catalog;
  trainee: { key: string; name: string };
  recheck?: Assignment;
  onClose: () => void;
}) {
  const assign = useAssign();
  const [form, dispatch] = useReducer(drillFormReducer, catalog, (c) => drillStart(c, recheck));
  const payload = buildAssignPayload(form, trainee.key, recheck);
  const save = () => payload && assign.mutate(payload, { onSuccess: () => { tutorialEvent("drill-given"); onClose(); } });
  return (
    <IfModal title={recheck ? `Recheck for ${trainee.name}` : `Give ${trainee.name} practice`} width={520} className={s.sheetBox}
      onClose={onClose}
      footer={(
        <div className={s.sheetFoot}>
          <button type="button" className={cn(s.btn, s.btnGrey)} onClick={onClose}>Cancel</button>
          <button type="button" className={cn(s.btn, s.btnBlue)} disabled={!payload || assign.isPending} onClick={save}>
            {assign.isPending ? "Saving…" : "Give Practice"}
          </button>
        </div>
      )}>
      <div className={s.sheet}>
        <SituationSelect catalog={catalog} label="What to practise" value={form.scenario} fanType={form.fanType}
          onChange={(sc, f) => dispatch({ type: "situation", scenario: sc, fanType: f })} />
        <label className={s.filterCheck}>
          <input type="checkbox" checked={form.hidden} onChange={(e) => dispatch({ type: "hidden", value: e.target.checked })} />
          Hide the mood meter (they read him on their own)
        </label>
        <label className={s.editorField}>
          <span className={s.editorLabel}>Note for them (optional)</span>
          <input aria-label="Drill note" className={s.filterSelect} maxLength={300} value={form.note} onChange={(e) => dispatch({ type: "note", value: e.target.value })}
            placeholder="e.g. build trust before any set" />
        </label>
        {recheck?.score_total != null && <p className={s.sheetHint}>Their first try scored {recheck.score_total}. The recheck shows beside it.</p>}
        {assign.error && <p role="alert" className={s.alertText}>{assign.error.message}</p>}
      </div>
    </IfModal>
  );
}

export function LiveStart({ catalog, trainee, onClose }: { catalog: Catalog; trainee: { key: string; name: string }; onClose: () => void }) {
  const router = useRouter();
  const create = useCreateTrainingSession();
  const [form, dispatch] = useReducer(drillFormReducer, catalog, (c) => drillStart(c));
  const payload = buildLivePayload(form, trainee.key);
  const start = () => payload && create.mutate(payload,
    { onSuccess: (r) => router.push(`/training?session=${encodeURIComponent(String(r.id))}`) });
  return (
    <IfModal title={`Live Chat with ${trainee.name}`} width={520} className={s.sheetBox} onClose={onClose}
      footer={(
        <div className={s.sheetFoot}>
          <button type="button" className={cn(s.btn, s.btnGrey)} onClick={onClose}>Cancel</button>
          <button type="button" className={cn(s.btn, s.btnBlue)} disabled={!payload || create.isPending} onClick={start}>
            {create.isPending ? "Starting…" : "Start Live Chat"}
          </button>
        </div>
      )}>
      <div className={s.sheet}>
        <p className={s.sheetHint}>You play the fan. {trainee.name} sees the chat in their Training and writes as the creator; you write his lines and decide whether he buys each set. Either of you can end it for the usual score.</p>
        <SituationSelect catalog={catalog} label="The fan you play" value={form.scenario} fanType={form.fanType}
          onChange={(sc, f) => dispatch({ type: "situation", scenario: sc, fanType: f })} />
        {create.error && <p role="alert" className={s.alertText}>{create.error.message}</p>}
      </div>
    </IfModal>
  );
}

