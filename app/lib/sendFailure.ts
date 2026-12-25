export interface SendFailure {
  reason?: string;
  refusedMediaIds?: number[];
  uncertain?: true;
  paused?: true;
  updating?: true;
  consent?: true;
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
export const isCellMode = (text: string | undefined): boolean => /(?:^|: )platform_lacks:[^:]+:cell_mode$/.test(text ?? "");
export const UNREACHABLE_REASON = "Can't reach the platform right now.";
export const TIMED_OUT_REASON = "The platform timed out.";
const TRANSPORT_REASON = new Map<unknown, string>([
  ["network", UNREACHABLE_REASON], ["proxy_unreachable", UNREACHABLE_REASON], ["timeout", TIMED_OUT_REASON],
]);

export function plainReason(reason: string | undefined, status?: number, platform?: string): string | undefined {
  if (isCellMode(reason)) return cellModeReason(platform);
  if (reason?.startsWith("platform_lacks:")) return lacksReason(platform);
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
  if (typeof own === "string" && own) {
    return { reason: own, refusedMediaIds: numericIds(detail?.owned_media) };
  }

  const transport = TRANSPORT_REASON.get(detail?.upstream_status);
  if (transport) return { reason: transport };
  const raw = detail?.upstream_body;
  if (typeof raw !== "string") return {};
  if (detail?.upstream_status === "send_window_expired") return { reason: raw };
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    const text = raw.trim();
    return typeof detail?.upstream_status === "number" && text && !/^[<{[]/.test(text) ? { reason: text } : {};
  }
  const error = (parsed as {
    error?: { message?: unknown; payload?: { removeFromInputMediaIds?: unknown } };
  })?.error;
  return {
    reason: typeof error?.message === "string" ? error.message : undefined,
    refusedMediaIds: numericIds(error?.payload?.removeFromInputMediaIds),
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

function numericIds(raw: unknown): number[] | undefined {
  if (!Array.isArray(raw)) return undefined;
  const ids = raw.map(Number).filter((n) => Number.isFinite(n) && n > 0);
  return ids.length ? ids : undefined;
}

