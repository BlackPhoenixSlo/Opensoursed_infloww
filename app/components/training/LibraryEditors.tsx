"use client";


import { useReducer, useState } from "react";

import { IfModal } from "@/components/ui/infloww";
import { useTrainingLibrary, type Catalog } from "@/lib/training";
import { cn } from "@/lib/utils";
import {
  canSaveFan, canSaveScenario, fanErrors, fanPayload, fanReducer, fanStart, LIMITS, scenarioErrors, scenarioPayload,
  scenarioReducer, scenarioStart, type FanForm, type ScenarioForm,
} from "./builderForm";
import { Dial } from "./Dials";
import s from "./training.module.css";

function Field({ label, hint, children }: { label: string; hint?: string; children: React.ReactNode }) {
  return (
    <label className={s.editorField}>
      <span className={s.editorLabel}>{label}</span>
      {children}
      {hint && <span className={s.editorHint}>{hint}</span>}
    </label>
  );
}

const BUILT_IN_SITUATIONS = (c: Catalog) => c.scenarios.filter((x) => !x.custom);

export function FanEditor({ catalog, initial, onClose }: { catalog: Catalog; initial?: FanForm; onClose: () => void }) {
  const [from, setFrom] = useState<string>("");
  const [f, dispatch] = useReducer(fanReducer, initial ?? fanStart(catalog, null));
  const { saveFan, deleteFan } = useTrainingLibrary();
  const [tried, setTried] = useState(false);
  const errors = fanErrors(f);
  const save = () => {
    setTried(true);
    if (!canSaveFan(f)) return;
    saveFan.mutate(fanPayload(f), { onSuccess: onClose });
  };
  const set = (key: "label" | "blurb" | "about" | "style" | "wants" | "name") =>
    (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => dispatch({ type: "field", key, value: e.target.value });
  return (
    <IfModal title={f.id ? "Edit Fan Type" : "New Fan Type"} width={720} className={s.sheetBox} onClose={onClose}
      footer={(
        <div className={s.sheetFoot}>
          {f.id && (
            <button type="button" className={cn(s.btn, s.btnGrey, s.btnDanger)} disabled={deleteFan.isPending}
              onClick={() => deleteFan.mutate(f.id!, { onSuccess: onClose })}>Delete</button>
          )}
          <span className={s.flexSpacer} />
          <button type="button" className={cn(s.btn, s.btnGrey)} onClick={onClose}>Cancel</button>
          <button type="button" className={cn(s.btn, s.btnBlue)} onClick={save} disabled={saveFan.isPending}>
            {saveFan.isPending ? "Saving…" : "Save Fan Type"}
          </button>
        </div>
      )}>
      <div className={s.editor}>
        {!f.id && (
          <Field label="Start from" hint="Copy an existing fan, then change what you need.">
            <select className={s.input} value={from}
              onChange={(e) => { setFrom(e.target.value); dispatch({ type: "reset", form: fanStart(catalog, e.target.value || null) }); }}>
              <option value="">Blank</option>
              {catalog.fan_types.map((o) => <option key={o.id} value={o.id}>{o.label}</option>)}
            </select>
          </Field>
        )}
        <div className={s.editorGrid}>
          <Field label="Fan type name"><input className={s.input} value={f.label} maxLength={LIMITS.label} onChange={set("label")} placeholder="Gym bro on a budget" /></Field>
          <Field label="His first name" hint="Fictional. Shown in the chat."><input className={s.input} value={f.name} maxLength={LIMITS.name} onChange={set("name")} placeholder="tyler" /></Field>
        </div>
        <Field label="Who he is"><textarea className={s.textareaField} rows={2} value={f.about} maxLength={LIMITS.text} onChange={set("about")} placeholder="24, works in construction, subscribed last week, flirty but careful with money" /></Field>
        <Field label="How he writes"><textarea className={s.textareaField} rows={2} value={f.style} maxLength={LIMITS.text} onChange={set("style")} placeholder="short, lowercase, lots of 'lol', never uses full stops" /></Field>
        <Field label="What he wants"><textarea className={s.textareaField} rows={2} value={f.wants} maxLength={LIMITS.text} onChange={set("wants")} placeholder="attention first, then gym content, hates feeling sold to" /></Field>
        <Field label="One-line summary" hint="Shown on the fan's card. Leave empty to use “Who he is”."><input className={s.input} value={f.blurb} maxLength={LIMITS.text} onChange={set("blurb")} /></Field>
        <div className={s.editorDials}>
          <p className={s.editorSection}>How he behaves</p>
          {catalog.sliders.map((sl) => (
            <Dial key={sl.id} slider={sl} value={f.dials[sl.id] ?? sl.default}
              onChange={(v) => dispatch({ type: "dial", id: sl.id, value: v })} />
          ))}
        </div>
        {tried && errors.length > 0 && <ul className={s.editorErrors}>{errors.map((e) => <li key={e}>{e}</li>)}</ul>}
        {saveFan.error && <p role="alert" className={s.alertText}>{saveFan.error.message}</p>}
      </div>
    </IfModal>
  );
}

export function ScenarioEditor({ catalog, initial, onClose }: { catalog: Catalog; initial?: ScenarioForm; onClose: () => void }) {
  const [sc, dispatch] = useReducer(scenarioReducer, initial ?? scenarioStart(catalog));
  const { saveScenario, deleteScenario } = useTrainingLibrary();
  const [tried, setTried] = useState(false);
  const errors = scenarioErrors(sc);
  const save = () => {
    setTried(true);
    if (!canSaveScenario(sc)) return;
    saveScenario.mutate(scenarioPayload(sc), { onSuccess: onClose });
  };
  const set = (key: "label" | "blurb" | "goal" | "opening_line" | "twist" | "fan_type") =>
    (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>) =>
      dispatch({ type: "field", key, value: e.target.value });
  return (
    <IfModal title={sc.id ? "Edit Scenario" : "New Scenario"} width={680} className={s.sheetBox} onClose={onClose}
      footer={(
        <div className={s.sheetFoot}>
          {sc.id && (
            <button type="button" className={cn(s.btn, s.btnGrey, s.btnDanger)} disabled={deleteScenario.isPending}
              onClick={() => deleteScenario.mutate(sc.id!, { onSuccess: onClose })}>Delete</button>
          )}
          <span className={s.flexSpacer} />
          <button type="button" className={cn(s.btn, s.btnGrey)} onClick={onClose}>Cancel</button>
          <button type="button" className={cn(s.btn, s.btnBlue)} onClick={save} disabled={saveScenario.isPending}>
            {saveScenario.isPending ? "Saving…" : "Save Scenario"}
          </button>
        </div>
      )}>
      <div className={s.editor}>
        <Field label="Scenario name"><input className={s.input} value={sc.label} maxLength={LIMITS.label} onChange={set("label")} placeholder="Birthday freebie" /></Field>
        <Field label="What it tests" hint="Shown to the trainee after scoring."><textarea className={s.textareaField} rows={2} value={sc.goal} maxLength={LIMITS.text} onChange={set("goal")} placeholder="Keep the price when he asks for a free gift; make it feel special instead." /></Field>
        <Field label="His opening message" hint="Optional. Sent as his first line, word for word.">
          <input className={s.input} value={sc.opening_line} maxLength={LIMITS.opening} onChange={set("opening_line")} placeholder="its my birthday today 🥺 got a gift for me?" />
        </Field>
        <div className={s.editorGrid}>
          <Field label="What happens" hint="The situation the chat plays out.">
            <select className={s.input} value={sc.twist} onChange={set("twist")}>
              {BUILT_IN_SITUATIONS(catalog).map((o) => <option key={o.id} value={o.id}>{o.id === "open" ? "Nothing special" : o.label}</option>)}
            </select>
          </Field>
          <Field label="Fan">
            <select className={s.input} value={sc.fan_type ?? ""} onChange={set("fan_type")}>
              {catalog.fan_types.map((o) => <option key={o.id} value={o.id}>{o.label}</option>)}
            </select>
          </Field>
        </div>
        <Field label="Card summary" hint="Shown on the scenario's card. Leave empty to use “What it tests”."><input className={s.input} value={sc.blurb} maxLength={LIMITS.text} onChange={set("blurb")} /></Field>
        {tried && errors.length > 0 && <ul className={s.editorErrors}>{errors.map((e) => <li key={e}>{e}</li>)}</ul>}
        {saveScenario.error && <p role="alert" className={s.alertText}>{saveScenario.error.message}</p>}
      </div>
    </IfModal>
  );
}
