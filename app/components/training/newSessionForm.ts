import type { Catalog, CreateSession } from "@/lib/training";

export interface NewSessionForm {
  scenario: string;
  fanType: string;
  difficulty: Record<string, number>;
  preset: string | null;
  meterHidden: boolean;
}

export type FormAction =
  | { type: "scenario"; id: string }
  | { type: "fanType"; id: string }
  | { type: "slider"; id: string; value: number }
  | { type: "preset"; id: string; values: Record<string, number> }
  | { type: "meterHidden"; value: boolean };

export const INITIAL_NEW_SESSION: NewSessionForm = { scenario: "", fanType: "", difficulty: {}, preset: null, meterHidden: false };

export function newSessionReducer(s: NewSessionForm, a: FormAction): NewSessionForm {
  switch (a.type) {
    case "scenario":
      return { ...s, scenario: a.id };
    case "fanType":
      return { ...s, fanType: a.id };
    case "slider":
      return { ...s, difficulty: { ...s.difficulty, [a.id]: a.value }, preset: null };
    case "preset":
      return { ...s, difficulty: { ...a.values }, preset: a.id };
    case "meterHidden":
      return { ...s, meterHidden: a.value };
  }
}

export function effectiveForm(s: NewSessionForm, c: Catalog | undefined): NewSessionForm {
  if (!c) return s;
  const known = (id: string, opts: { id: string }[]) => (opts.some((o) => o.id === id) ? id : opts[0]?.id ?? "");
  const difficulty: Record<string, number> = {};
  for (const sl of c.sliders) {
    const v = s.difficulty[sl.id];
    difficulty[sl.id] = v === undefined ? sl.default : Math.min(sl.max, Math.max(sl.min, v));
  }
  const preset = s.preset ?? (Object.keys(s.difficulty).length === 0
    ? c.presets?.find((p) => c.sliders.every((sl) => (p.values[sl.id] ?? sl.default) === difficulty[sl.id]))?.id ?? null
    : null);
  return { scenario: known(s.scenario, c.scenarios), fanType: known(s.fanType, c.fan_types), difficulty, preset, meterHidden: s.meterHidden };
}

export function buildCreatePayload(s: NewSessionForm, c: Catalog | undefined, paid = false): CreateSession | null {
  const e = effectiveForm(s, c);
  if (!c || !e.scenario || !e.fanType) return null;
  return { scenario: e.scenario, fan_type: e.fanType, difficulty: e.difficulty, ...(paid && e.meterHidden ? { meter_hidden: true } : {}) };
}
