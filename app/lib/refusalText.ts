import type { AccountPlatform } from "@/lib/platformTable";
import { ApiKeyError, RelayError } from "@/lib/relay";
import { detailText } from "@/lib/refusalDetail";

export { WHOLE_VAULT } from "@/lib/refusalDetail";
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

export function refusalText(err: unknown, platform?: AccountPlatform | null): string {
  if (err instanceof ApiKeyError) return `${err.payload.message} ${err.payload.fix}`;
  if (err instanceof RelayError) return detailText(err, platform) ?? GENERIC_REFUSAL;
  return "Could not reach the relay.";
}
