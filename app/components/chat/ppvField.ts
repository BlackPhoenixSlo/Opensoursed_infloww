import { MP } from "@/lib/messagesPro";
import { cn } from "@/lib/utils";

export const FIELD_BOX = cn(
  MP.ppvRow.input,
  "bg-bg border-border focus-within:border-accent has-disabled:opacity-40",
);

export const FIELD = cn(FIELD_BOX, "focus:outline-none placeholder:text-muted disabled:opacity-40");

export function toLocalInput(d: Date): string {
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}
