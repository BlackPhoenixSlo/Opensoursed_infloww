import { capForRefusal, lacksCapReason } from "@/lib/capabilityPresentation";
import { exactIds, type FanId } from "@/lib/fanId";

export interface SendFailure {
  reason?: string;
  refusedMediaIds?: FanId[];
  uncertain?: true;
  paused?: true;
  updating?: true;
  consent?: true;
  code?: string;
}

export const UNCERTAIN_REASON = "May have sent — check the chat before sending again";
export const UNCERTAIN_POST_REASON = "May have posted — check Unconfirmed Sends before posting again";
export const UNCERTAIN_STORY_REASON = "May have added to story — check Unconfirmed Sends before trying again";
export const UNCERTAIN: SendFailure = { reason: UNCERTAIN_REASON, uncertain: true };
export const PAUSED_REASON = "Nothing went out. Try again in a minute.";
export const PAUSED: SendFailure = { reason: PAUSED_REASON, paused: true };
export const notYetReason = (platform = "this platform") => `Not available on ${platform} yet`;
export const lacksReason = (platform = "This platform") => `${platform} doesn't support this`;
export const NOT_YET_REASON = notYetReason();
export const cellModeReason = (platform = "This platform") => `${platform} mass messages are off on this server for now. Ask the owner.`;
export const UNREACHABLE_REASON = "Can't reach the platform right now.";
export const TIMED_OUT_REASON = "The platform timed out.";
const TRANSPORT_REASON = new Map<unknown, string>([
  ["network", UNREACHABLE_REASON], ["proxy_unreachable", UNREACHABLE_REASON], ["timeout", TIMED_OUT_REASON],
]);

const SUFFIX_REFUSAL = /(?:^|: )platform_lacks:[^:]+:(cell_mode|list_gone|list_incomplete|audience_empty|audience_changed|audience_unknown|contact_guard:(\d+))$/;
const SUFFIX_TEXT: Record<string, (platform?: string) => string> = {
  cell_mode: (platform) => cellModeReason(platform),
  list_gone: () => "That list no longer exists.",
  list_incomplete: () => "Couldn't read the whole list. Nothing was sent. Try again.",
  audience_empty: () => "No one is left on this list to send to. Nothing was sent.",
  audience_changed: () => "The list changed while sending. Nothing went out. Try again.",
  audience_unknown: () => "Can't tell who this scheduled mass reaches, so it can't be cancelled here.",
};

export function suffixReason(text: string | undefined, platform?: string): string | undefined {
  const m = SUFFIX_REFUSAL.exec(text ?? "");
  if (!m) return undefined;
  if (!m[2]) return SUFFIX_TEXT[m[1]](platform);
  const fans = m[2] === "1" ? "1 fan on this list" : `${m[2]} fans on this list`;
  return `${fans} must be left out and ${platform ?? "this platform"} can't skip them. Nothing was sent.`;
}

export function plainReason(reason: string | undefined, status?: number, platform?: string): string | undefined {
  const suffix = suffixReason(reason, platform);
  if (suffix) return suffix;
  if (reason?.startsWith("platform_lacks:")) {
    return capForRefusal(reason) === "media_files" ? lacksCapReason(platform ?? "This platform", "media_files") : lacksReason(platform);
  }
  if (reason?.startsWith("not_built:") || (!reason && status === 501)) return notYetReason(platform);
  return reason ?? (status ? `HTTP ${status}` : undefined);
}

// A refused item is not a duration ceiling near 5:00: videos over 300s were delivered (measured); OF's vault API exposes no cause.
export function parseSendFailure(body: unknown): SendFailure {
  const rawDetail = (body as { detail?: unknown })?.detail;
  if (typeof rawDetail === "string" && /^(not_built|platform_lacks):/.test(rawDetail)) return { reason: plainReason(rawDetail) };
  const detail = (body as {
    detail?: { message?: unknown; owned_media?: unknown; upstream_body?: unknown; upstream_status?: unknown; op_state?: unknown; error?: unknown; consent_retryable?: unknown };
  })?.detail;
  if (detail?.op_state === "uncertain" || detail?.error === "op_uncertain" || detail?.error === "op_pending") {
    return { ...UNCERTAIN };
  }
  if (detail?.error === "writes_paused") return { ...PAUSED };
  if (detail?.error === "consent_required" && detail.consent_retryable === true) {
    return { consent: true, reason: typeof detail.message === "string" ? detail.message : undefined };
  }
  // `_proxy` truncates upstream_body at 2000 chars, so a very long OF error parses to nothing.
  const own = detail?.message;
  const raw = detail?.upstream_body;
  const code = typeof raw === "string" && /^[a-z][a-z0-9_]*$/.test(raw) ? { code: raw } : {};
  if (typeof own === "string" && own) {
    return { reason: own, refusedMediaIds: mediaIds(detail?.owned_media), ...code };
  }

  const transport = TRANSPORT_REASON.get(detail?.upstream_status);
  if (transport) return { reason: transport };
  if (typeof raw !== "string") return {};
  if (detail?.upstream_status === "send_window_expired") return { reason: raw };
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    const text = raw.trim();
    return typeof detail?.upstream_status === "number" && text && !/^[<{[]/.test(text) ? { reason: text, ...code } : {};
  }
  const error = (parsed as {
    error?: { message?: unknown; payload?: { removeFromInputMediaIds?: unknown } };
  })?.error;
  return {
    reason: typeof error?.message === "string" ? error.message : undefined,
    refusedMediaIds: mediaIds(error?.payload?.removeFromInputMediaIds),
  };
}

export type SendSurface = "chat" | "post" | "story";

const SURFACE_UNCERTAIN: Record<SendSurface, string> = {
  chat: UNCERTAIN_REASON,
  post: UNCERTAIN_POST_REASON,
  story: UNCERTAIN_STORY_REASON,
};

export function sendFailureMessage(error: unknown, surface: SendSurface = "chat"): string | null {
  const body = error && typeof error === "object" && "body" in error ? (error as { body?: unknown }).body : undefined;
  if (body === undefined) return null;
  const parsed = parseSendFailure(body);
  if (parsed.uncertain) return SURFACE_UNCERTAIN[surface];
  return parsed.reason ?? null;
}

function mediaIds(raw: unknown): FanId[] | undefined {
  if (!Array.isArray(raw)) return undefined;
  const ids = exactIds(raw);
  return ids.length ? ids : undefined;
}

