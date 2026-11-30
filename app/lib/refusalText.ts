import { ApiKeyError, RelayError } from "@/lib/relay";

export const WHOLE_VAULT = "Ask the owner: this needs access to the whole vault.";
export const GENERIC_REFUSAL = "The relay could not do that. Try again in a minute.";

function objectDetail(err: unknown): Record<string, unknown> | null {
  if (!(err instanceof RelayError)) return null;
  const body = err.body as { detail?: unknown } | null | undefined;
  const detail = body && typeof body === "object" ? body.detail : undefined;
  return detail && typeof detail === "object" && !Array.isArray(detail) ? (detail as Record<string, unknown>) : null;
}

export function errorCode(err: unknown): string | null {
  const code = objectDetail(err)?.error;
  return typeof code === "string" ? code : null;
}

export function refusalText(err: unknown): string {
  if (err instanceof ApiKeyError) return `${err.payload.message} ${err.payload.fix}`;
  if (err instanceof RelayError) {
    const body = err.body as { detail?: unknown } | null | undefined;
    const raw = body && typeof body === "object" ? body.detail : undefined;
    if (typeof raw === "string" && raw.trim()) return raw;
    const d = objectDetail(err);
    if (d) {
      if (typeof d.blocked_reason === "string" && d.blocked_reason.trim()) return d.blocked_reason;
      if (d.error === "folder_not_allowed") return WHOLE_VAULT;
      if (typeof d.message === "string" && d.message.trim()) return d.message;
    }
    return GENERIC_REFUSAL;
  }
  return "Could not reach the relay.";
}
