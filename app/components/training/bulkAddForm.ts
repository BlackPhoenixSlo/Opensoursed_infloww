import { parseTrainees, type TraineeRow } from "@/lib/training";

export type BulkResult = Record<number, "added" | string>;

export interface BulkAddForm {
  text: string;
  rows: TraineeRow[] | null;
  busy: boolean;
  result: BulkResult;
}

export type BulkAction =
  | { type: "text"; value: string }
  | { type: "file"; text: string }
  | { type: "check" }
  | { type: "edit" }
  | { type: "start" }
  | { type: "result"; line: number; value: string }
  | { type: "finish" };

export const INITIAL_BULK: BulkAddForm = { text: "", rows: null, busy: false, result: {} };

export function bulkAddReducer(s: BulkAddForm, a: BulkAction): BulkAddForm {
  switch (a.type) {
    case "text":
      return { ...s, text: a.value };
    case "file":
      return { ...s, text: a.text, rows: parseTrainees(a.text) };
    case "check":
      return { ...s, rows: parseTrainees(s.text) };
    case "edit":
      return { ...s, rows: null };
    case "start":
      return { ...s, busy: true };
    case "result":
      return { ...s, result: { ...s.result, [a.line]: a.value } };
    case "finish":
      return { ...s, busy: false };
  }
}

export const goodRows = (s: BulkAddForm) => (s.rows ?? []).filter((r) => !r.error);

export function bulkView(s: BulkAddForm) {
  const good = goodRows(s).length;
  return {
    canCheck: !!s.text.trim(),
    good,
    canAdd: good > 0 && !s.busy,
    done: Object.keys(s.result).length > 0,
    added: Object.values(s.result).filter((v) => v === "added").length,
  };
}
