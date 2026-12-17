import { toZonedInput } from "@/lib/shifts";

import type { ExtrasDraft } from "./SmartMessageFields";

type ScheduleDraft = Pick<ExtrasDraft, "frequency" | "startsOn" | "startsAt" | "endsOn" | "endsAt">;

export function scheduleSummary(d: ScheduleDraft, tz: string, opts: { frequency?: boolean } = {}): string[] {
  const when = (on: boolean, iso: string | null, off: string) =>
    !on ? off : iso ? toZonedInput(iso, tz).replace("T", " ") : "on a date to pick";
  const dates = `Effective ${when(d.startsOn, d.startsAt, "immediately")}, expires ${when(d.endsOn, d.endsAt, "never")}`;
  if (!opts.frequency) return [dates];
  return [d.frequency === "every" ? "Every time it's triggered" : "Once", dates];
}
