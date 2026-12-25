import { capabilityPresentation, capForRefusal, UNKNOWN_PLATFORM_REASON } from "@/lib/capabilityPresentation";
import { DEFAULT_PLATFORM, platformRow, type AccountPlatform } from "@/lib/platformTable";
import { cellModeReason, isCellMode } from "@/lib/sendFailure";

export const WHOLE_VAULT = "Ask the owner: this needs access to the whole vault.";

const ROUTE_PROSE = /^(.+): not on this platform$/;
const LACKS = /^platform_lacks:([^:]+)/;
const CODE = /(?:^|: )(platform_lacks|not_built|platform_unknown):([^:]+)/;

const LACK_NOUN: Readonly<Record<string, string>> = {
  renewal_state: "Subscription renewal",
};

const lackNoun = (lack: string): string => LACK_NOUN[lack] ?? lack.replaceAll("_", " ");

type Refused = { status: number; body: unknown };

function refused(err: unknown): err is Refused {
  return typeof err === "object" && err !== null && typeof (err as Refused).status === "number" && "body" in err;
}

function detailOf(err: unknown): unknown {
  const body = refused(err) ? err.body : null;
  return body && typeof body === "object" ? (body as { detail?: unknown }).detail : undefined;
}

export function namesLack(err: unknown): boolean {
  const detail = detailOf(err);
  return typeof detail === "string" && LACKS.test(detail);
}

export function isPlatformLacks(err: unknown): boolean {
  return refused(err) && (err.status === 501 || namesLack(err));
}

export function namesPlatform(platform: AccountPlatform | null | undefined): platform is AccountPlatform {
  return !!platformRow(platform) && platform !== DEFAULT_PLATFORM;
}

export function platformRefusalText(detail: string, platform: AccountPlatform | null | undefined): string {
  const row = namesPlatform(platform) ? platformRow(platform) : undefined;
  if (isCellMode(detail)) return cellModeReason(row?.label);
  if (!row) return detail;
  const prose = ROUTE_PROSE.exec(detail)?.[1];
  if (prose) return `${prose}: not on ${row.label}`;
  const cap = capForRefusal(detail);
  const shown = cap ? capabilityPresentation(row.key, cap) : null;
  if (shown && shown.mode !== "show") return shown.reason;
  const lacked = LACKS.exec(detail)?.[1];
  return lacked ? `${lackNoun(lacked)}: not on ${row.label}` : detail;
}

export function detailText(err: unknown, platform?: AccountPlatform | null): string | null {
  const detail = detailOf(err);
  if (typeof detail === "string") return detail.trim() ? platformRefusalText(detail, platform) : null;
  if (!detail || typeof detail !== "object" || Array.isArray(detail)) return null;
  const d = detail as Record<string, unknown>;
  if (typeof d.blocked_reason === "string" && d.blocked_reason.trim()) return d.blocked_reason;
  if (d.error === "folder_not_allowed") return WHOLE_VAULT;
  if (typeof d.message === "string" && d.message.trim()) return d.message;
  return null;
}

export function plainRefusal(err: unknown, platform?: AccountPlatform | null): { text: string; code: string | null } | null {
  const text = detailText(err, platform);
  if (text === null) return null;
  const detail = detailOf(err);
  const code = typeof detail === "string" && CODE.test(detail) ? detail : null;
  return { text: codeText(text) ?? text, code };
}

export function codeText(text: string): string | null {
  if (isCellMode(text)) return cellModeReason();
  const raw = CODE.exec(text);
  if (!raw) return null;
  return raw[1] === "platform_unknown" ? UNKNOWN_PLATFORM_REASON : `${lackNoun(raw[2])}: not on this platform`;
}
