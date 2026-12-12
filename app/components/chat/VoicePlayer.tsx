import { proxyImage } from "@/lib/mediaUrl";

type VoiceVariant = { url?: string | null } | null;

type VoiceMedia = {
  files?: { full?: VoiceVariant; source?: VoiceVariant } | null;
  url?: string | null;
};

export function voiceUrl(m: VoiceMedia & { id?: number | string | null }): string | null {
  return m.files?.full?.url || m.files?.source?.url || m.url || null;
}

export function VoicePlayer({ url, accountId, mediaId, autoPlay, className, processing }: {
  url: string | null;
  accountId: string | null;
  mediaId?: number;
  autoPlay?: boolean;
  className?: string;
  processing?: boolean;
}) {
  const src = proxyImage(url, accountId, mediaId);
  if (src) return <audio src={src} controls autoPlay={autoPlay} preload="none" aria-label="Voice message" className={className} />;
  return processing
    ? <span role="status" data-testid="voice-processing" className="text-xs opacity-70 animate-pulse">processing…</span>
    : <span className="text-xs opacity-70">audio</span>;
}
