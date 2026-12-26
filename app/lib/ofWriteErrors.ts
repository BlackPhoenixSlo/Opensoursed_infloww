import { RelayError } from "@/lib/relay";
import { parseSendFailure } from "@/lib/sendFailure";

export const SELECT_MODEL = "Select a model to save changes";

const NO_ROUTE: Record<number, string> = { 404: "Not Found", 405: "Method Not Allowed" };
// The Relay runs older code than the app, so the action never reached OF.
export const OLD_RELAY = "the Relay runs older code that cannot do this yet (restart it on the app's branch)";

export const message = (e: unknown) =>
  e instanceof RelayError && NO_ROUTE[e.status] !== undefined && (e.body as { detail?: unknown } | null)?.detail === NO_ROUTE[e.status]
    ? OLD_RELAY
    : e instanceof Error
      ? e.message
      : String(e);
export const ofErrorMessage = (e: unknown): string | null => (e instanceof RelayError ? (parseSendFailure(e.body).reason ?? null) : null);
export function unresolvedId(body: unknown): number | null {
  const d = (body as { detail?: { reason?: unknown; id?: unknown } } | null)?.detail;
  return d?.reason === "create_unresolved" && typeof d.id === "number" ? d.id : null;
}
