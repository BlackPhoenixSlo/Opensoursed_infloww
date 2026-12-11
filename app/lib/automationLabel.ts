const AUTOMATION_LABELS: Record<string, string> = {
  welcome_chatter_for_info: "Info-gather",
  of_ai_chat: "Info-gather",
  welcome: "Welcome",
  deep_convo: "Deep Convo",
  followup: "Follow-up",
  autoreply: "Auto-reply",
  reply_mass_funnel: "Funnel reply",
  send_mass_message: "Mass message",
  mass_nudge: "Mass nudge",
  online_blast: "Online blast",
  nudge_online: "Online nudge",
  detected_blast: "Detected mass message",
  gen_info: "Profiler",
  ai_chatter: "AI Chatter",
  ai_upseller: "AI Upseller",
  full_ai_chat: "Full AI",
  full_ai_live: "Full AI",
};

export function automationLabel(kind?: string | null): string | null {
  if (!kind) return null;
  return AUTOMATION_LABELS[kind] ?? kind;
}
