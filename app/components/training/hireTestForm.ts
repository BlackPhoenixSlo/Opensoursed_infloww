export interface HireForm {
  name: string;
  contact: string;
}

export type HireAction = { type: "edit"; field: keyof HireForm; value: string };

export const INITIAL_HIRE_FORM: HireForm = { name: "", contact: "" };

export function hireFormReducer(s: HireForm, a: HireAction): HireForm {
  return { ...s, [a.field]: a.value };
}

export const canSubmit = (s: HireForm) => !!s.name.trim();

export function buildPayload(s: HireForm): HireForm | null {
  return canSubmit(s) ? { name: s.name.trim(), contact: s.contact.trim() } : null;
}
