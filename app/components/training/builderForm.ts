import type { Catalog, CustomFan, CustomScenario } from "@/lib/training";

export const LIMITS = { label: 40, name: 24, text: 300, opening: 200 } as const;

export type FanForm = CustomFan;
export type ScenarioForm = CustomScenario;

export type FanAction =
  | { type: "field"; key: "label" | "blurb" | "about" | "style" | "wants" | "name"; value: string }
  | { type: "dial"; id: string; value: number }
  | { type: "reset"; form: FanForm };

export type ScenarioAction =
  | { type: "field"; key: "label" | "blurb" | "goal" | "opening_line" | "twist" | "fan_type"; value: string }
  | { type: "reset"; form: ScenarioForm };

export function fanReducer(s: FanForm, a: FanAction): FanForm {
  switch (a.type) {
    case "field": return { ...s, [a.key]: a.value };
    case "dial": return { ...s, dials: { ...s.dials, [a.id]: a.value } };
    case "reset": return a.form;
  }
}

export function scenarioReducer(s: ScenarioForm, a: ScenarioAction): ScenarioForm {
  switch (a.type) {
    case "field": return { ...s, [a.key]: a.value };
    case "reset": return a.form;
  }
}

const defaults = (c: Catalog | undefined) => Object.fromEntries((c?.sliders ?? []).map((sl) => [sl.id, sl.default]));

export function fanStart(c: Catalog | undefined, fromId: string | null): FanForm {
  const base: FanForm = { label: "", blurb: "", about: "", style: "", wants: "", name: "", dials: defaults(c) };
  const src = fromId ? c?.fan_types.find((f) => f.id === fromId) : undefined;
  if (!src) return base;
  if (src.fan) return { ...src.fan, id: undefined, label: `${src.fan.label} copy`.slice(0, LIMITS.label) };
  return { ...base, label: `${src.label} copy`.slice(0, LIMITS.label), blurb: src.blurb };
}

export function scenarioStart(c: Catalog | undefined): ScenarioForm {
  return { label: "", blurb: "", goal: "", opening_line: "", twist: "open", fan_type: c?.fan_types[0]?.id ?? "" };
}

const fits = (v: string, max: number) => v.trim().length > 0 && v.length <= max;
const within = (v: string, max: number) => v.length <= max;

export function fanErrors(f: FanForm): string[] {
  const e: string[] = [];
  if (!fits(f.label, LIMITS.label)) e.push(`Give the fan type a name (up to ${LIMITS.label} characters).`);
  if (!fits(f.name, LIMITS.name)) e.push(`Give him a first name (up to ${LIMITS.name} characters).`);
  if (!fits(f.about, LIMITS.text)) e.push("Say who he is in a sentence.");
  for (const k of ["blurb", "style", "wants"] as const) if (!within(f[k], LIMITS.text)) e.push(`Keep "${k}" under ${LIMITS.text} characters.`);
  return e;
}

export function scenarioErrors(s: ScenarioForm): string[] {
  const e: string[] = [];
  if (!fits(s.label, LIMITS.label)) e.push(`Give the scenario a name (up to ${LIMITS.label} characters).`);
  if (!fits(s.goal, LIMITS.text)) e.push("Say what the scenario tests.");
  if (!within(s.opening_line, LIMITS.opening)) e.push(`Keep his opening message under ${LIMITS.opening} characters.`);
  if (!s.twist) e.push("Pick what happens in the chat.");
  return e;
}

export const canSaveFan = (f: FanForm) => fanErrors(f).length === 0;
export const canSaveScenario = (s: ScenarioForm) => scenarioErrors(s).length === 0;

export function fanPayload(f: FanForm): CustomFan {
  const t = (v: string) => v.trim();
  return {
    ...(f.id ? { id: f.id } : {}), label: t(f.label), blurb: t(f.blurb) || t(f.about), about: t(f.about),
    style: t(f.style), wants: t(f.wants), name: t(f.name), dials: { ...f.dials },
  };
}

export function scenarioPayload(s: ScenarioForm): CustomScenario {
  const t = (v: string) => v.trim();
  const out: CustomScenario = {
    label: t(s.label), blurb: t(s.blurb) || t(s.goal), goal: t(s.goal), opening_line: t(s.opening_line), twist: s.twist,
  };
  if (s.id) out.id = s.id;
  if (s.fan_type) out.fan_type = s.fan_type;
  return out;
}
