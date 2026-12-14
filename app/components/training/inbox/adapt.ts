import type { OFChatItem, OFMedia, OFMessage } from "@/lib/relay";
import type { Msg, Preset, SessionRow, VaultItem } from "@/lib/training";

export const CREATOR_ID = -1;
export const FAN_ID = -2;
export const PRACTICE_ACCOUNT = "practice";

function media(ids: string[], vault: VaultItem[]): OFMedia[] {
  return ids.map((id) => {
    const v = vault.find((x) => x.id === id);
    const url = v?.thumb ?? "";
    return { id: `practice-${id}`, type: "photo", url, canView: true, files: { thumb: { url }, full: { url } } };
  });
}

export function toOfMessages(msgs: Msg[], vault: VaultItem[], persona: string, fan: string): OFMessage[] {
  const creator = { id: CREATOR_ID, name: persona };
  const fanUser = { id: FAN_ID, name: fan };
  return msgs.filter((m) => m.side !== "system").map((m) => {
    const mine = m.side === "trainee";
    const priced = m.price_cents > 0;
    return {
      id: m.id,
      text: m.text,
      fromUser: mine ? creator : fanUser,
      toUser: mine ? fanUser : creator,
      createdAt: m.created_at,
      media: media(m.media, vault),
      mediaCount: m.media.length,
      isFree: !priced,
      ...(priced ? { price: m.price_cents / 100, isOpened: m.ppv_status === "unlocked", lockedText: false } : {}),
    };
  });
}

export function latestNotice(msgs: Msg[]): string | null {
  return msgs.findLast((m) => m.side === "system")?.text ?? null;
}

export function toChatItem(r: SessionRow, fanName: string): OFChatItem {
  const open = r.status !== "scored" && r.status !== "ended";
  const at = r.last_at ?? r.created_at;
  return {
    withUser: { id: r.id, name: fanName },
    __accountId: PRACTICE_ACCOUNT,
    isOnline: open,
    hasUnread: open && r.last_side === "fan",
    lastMessage: {
      id: 0,
      text: r.fan_pending && !r.last_text ? "" : (r.last_text ?? (r.status === "scored" ? "Scored" : "Practice chat")),
      createdAt: at,
      fromUser: { id: r.last_side === "trainee" ? PRACTICE_ACCOUNT : FAN_ID },
    },
  };
}

export function difficultyLabel(presets: Preset[] | undefined, dials: Record<string, number>): string {
  const p = (presets ?? []).find((x) => Object.entries(x.values).every(([k, v]) => dials[k] === v));
  return p ? p.label : "Custom";
}
