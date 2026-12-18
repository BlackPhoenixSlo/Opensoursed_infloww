import type { ExtrasDraft } from "./SmartMessageFields";

// Inside OnlyFans' ~24h per-chat delete window.
export const UNSEND_MAX_H = 23;

export type UnsendFields = Pick<ExtrasDraft, "unsendOn" | "unsendH" | "unsendM">;

export interface UnsendDraft extends UnsendFields {
  stop: boolean;
}

export type AutoUnsendAction =
  | { type: "open"; from: UnsendDraft }
  | { type: "patch"; patch: Partial<UnsendDraft> }
  | { type: "close" };

export function autoUnsendReducer(s: UnsendDraft | null, a: AutoUnsendAction): UnsendDraft | null {
  switch (a.type) {
    case "open": return a.from;
    case "patch": return s && { ...s, ...a.patch };
    case "close": return null;
  }
}

export const whole = (s: string) => (/^\d+$/.test(s.trim()) ? Number(s.trim()) : null);

export function unsendMinutes(d: UnsendFields): number | string {
  if (!d.unsendOn) return 0;
  const h = whole(d.unsendH || "0");
  const m = whole(d.unsendM || "0");
  if (h === null || m === null || h > UNSEND_MAX_H || m > 59 || (h === UNSEND_MAX_H && m > 0) || h * 60 + m === 0) {
    return `Unsend after 1 minute to ${UNSEND_MAX_H} hours`;
  }
  return h * 60 + m;
}
