import type { FreshnessValues } from "@/lib/creatorFreshness";
import type { RedCircle } from "./redCircle";

export type AmberCircle =
  | { kind: "none" }
  | { kind: "count"; text: string; n: number }
  | { kind: "grey" };

function draw(n: number): AmberCircle {
  if (!Number.isFinite(n) || n <= 0) return { kind: "none" };
  return { kind: "count", text: n >= 9 ? "9+" : String(n), n };
}

export function amberCircle(
  slot: FreshnessValues["unread_total"], redKind: RedCircle["kind"], routeOwe: number | null | undefined,
): AmberCircle {
  if (redKind === "grey") return { kind: "grey" };
  if (slot && "amber" in slot && typeof slot.amber === "number") return draw(slot.amber);
  if (typeof routeOwe === "number") return draw(routeOwe);
  if (routeOwe === null) return { kind: "grey" };
  return slot && "amber" in slot ? { kind: "grey" } : { kind: "none" };
}

export function amberTitle(c: AmberCircle): string | null {
  if (c.kind === "grey") return "awaiting reply unknown";
  return c.kind === "count" ? `${c.text} awaiting reply` : null;
}
