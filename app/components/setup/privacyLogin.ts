export const PRIVACY_T = {
  notJson: "That isn't valid JSON. Paste the whole blob the extension copied (starts with `{`).",
  wrongPlatform:
    "This isn't a privacy.com.br session. In the extension, click Copy privacy.com.br session, then paste again.",
  missing:
    "Missing token / accountId / user_agent. Open a logged-in privacy.com.br tab, click Copy privacy.com.br session " +
    "in the extension, then paste again.",
  malformed:
    "The accountId or token in this blob isn't in the shape the extension copies. Copy privacy.com.br session " +
    "again, then paste it without editing.",
  failed: "Couldn't link this privacy.com.br session.",
  unreachable: "Couldn't reach the relay. Check your connection, then try again.",
  otherCreator:
    "This session belongs to a different privacy.com.br account. Copy the session from this Creator's " +
    "privacy.com.br tab, then paste again.",
} as const;

export interface PrivacySessionBlob {
  platform: "privacy";
  accountId: string;
  token: string;
  user_agent: string;
  [field: string]: unknown;
}

export type PrivacyParse = { ok: true; blob: PrivacySessionBlob } | { ok: false; text: string };

const filled = (v: unknown): v is string => typeof v === "string" && v.trim() !== "";
const DIGITS = /^\d+$/;
const JWT = /^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$/;

export function parsePrivacyBlob(raw: string, expectedAccountId?: string): PrivacyParse {
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return { ok: false, text: PRIVACY_T.notJson };
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return { ok: false, text: PRIVACY_T.notJson };
  const p = parsed as Record<string, unknown>;
  if (p.platform !== "privacy") return { ok: false, text: PRIVACY_T.wrongPlatform };
  if (!filled(p.token) || !filled(p.accountId) || !filled(p.user_agent)) return { ok: false, text: PRIVACY_T.missing };
  if (!DIGITS.test(p.accountId) || !JWT.test(p.token)) return { ok: false, text: PRIVACY_T.malformed };
  if (expectedAccountId && p.accountId !== expectedAccountId) return { ok: false, text: PRIVACY_T.otherCreator };
  return { ok: true, blob: p as PrivacySessionBlob };
}

export function buildPayload(blob: PrivacySessionBlob, nickname: string): PrivacySessionBlob & { nickname?: string } {
  const nick = nickname.trim();
  return nick ? { ...blob, nickname: nick } : blob;
}

export function failureText(status: number, body: unknown, token: string): string {
  const detail = (body as { detail?: unknown } | null)?.detail;
  const said = typeof body === "string" ? body : typeof detail === "string" ? detail : JSON.stringify(body ?? null, null, 2);
  return `${PRIVACY_T.failed}\n\n${status} FAILED\n\n${said.split(token).join("[token hidden]")}`;
}
