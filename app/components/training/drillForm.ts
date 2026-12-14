import type { AssignBody, Assignment, Catalog, CreateSession } from "@/lib/training";

export interface DrillForm {
  scenario: string;
  fanType: string | null;
  hidden: boolean;
  note: string;
}

export type DrillAction =
  | { type: "situation"; scenario: string; fanType: string | null }
  | { type: "hidden"; value: boolean }
  | { type: "note"; value: string };

export function drillStart(c: Catalog, recheck?: Assignment): DrillForm {
  const first = c.situations?.[0]?.options[0];
  return recheck
    ? { scenario: recheck.scenario, fanType: recheck.fan_type ?? null, hidden: recheck.meter_hidden ?? false, note: "" }
    : { scenario: first?.scenario ?? c.scenarios[0]?.id ?? "", fanType: first?.fan_type ?? null, hidden: false, note: "" };
}

export function drillFormReducer(s: DrillForm, a: DrillAction): DrillForm {
  switch (a.type) {
    case "situation":
      return { ...s, scenario: a.scenario, fanType: a.fanType };
    case "hidden":
      return { ...s, hidden: a.value };
    case "note":
      return { ...s, note: a.value };
  }
}

export const canSubmit = (s: DrillForm) => !!s.scenario;

export function buildAssignPayload(s: DrillForm, traineeKey: string, recheck?: Assignment): AssignBody | null {
  if (!canSubmit(s)) return null;
  return {
    trainee_key: traineeKey, scenario: s.scenario, fan_type: s.fanType, meter_hidden: s.hidden,
    note: s.note.trim() || undefined, recheck_of: recheck?.id ?? null,
  };
}

export function buildLivePayload(s: DrillForm, traineeKey: string): CreateSession | null {
  if (!canSubmit(s)) return null;
  return { scenario: s.scenario, ...(s.fanType ? { fan_type: s.fanType } : {}), live_for: traineeKey };
}
