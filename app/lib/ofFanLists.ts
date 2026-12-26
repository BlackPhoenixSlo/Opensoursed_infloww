import type { QueryClient } from "@tanstack/react-query";

import { putFanDiscount } from "@/lib/fanDiscount";
import { afterChatWrite } from "@/lib/ofMirrorKeys";
import { relay, type OFUserMini } from "@/lib/relay";

// OF's automatic lists are never "added" by the Creator, so they do not light the star.
export const AUTO_LISTS = new Set(["fans", "following", "rebill_on", "rebill_off", "tagged", "recent", "purchased"]);

export interface UserList {
  id: number | string;
  name?: string;
  usersCount?: number;
  postsCount?: number;
  users?: (OFUserMini & { avatarThumbs?: { c50?: string | null; c144?: string | null } | null })[];
}

export function formatCount(n: number): string {
  const { length } = `${n}`;
  return length >= 8 ? `${(n / 1e6).toFixed(1)}M` : length >= 7 ? `${(n / 1e6).toFixed(2)}M` : length >= 4 ? `${(n / 1e3).toFixed(1)}K` : String(n);
}

const plural = (n: number, one: string, many: string) => `${formatCount(n)} ${n === 1 ? one : many}`;
const SUBLINE: Record<string, { empty?: string; counts?: [none: string, one: string, many: string] }> = {
  recent: { empty: "No new subscribers in the last 24 hours" },
  purchased: { counts: ["No purchase", "purchase", "purchases"] },
};
export function listSubline(l: UserList): string[] {
  const own = SUBLINE[String(l.id)];
  if (!l.usersCount) return [own?.empty ?? "empty"];
  const n = l.postsCount ?? 0;
  const second = own?.counts ? (n ? plural(n, own.counts[1], own.counts[2]) : own.counts[0]) : n ? plural(n, "post", "posts") : null;
  return [plural(l.usersCount, "user", "users"), ...(second ? [second] : [])];
}

export interface ChatToolWrites {
  rename(name: string): Promise<unknown>;
  note(text: string): Promise<unknown>;
  list(listId: string, on: boolean): Promise<unknown>;
  discount(discount: number, period: number): Promise<unknown>;
  restrict(on: boolean): Promise<unknown>;
  block(on: boolean): Promise<unknown>;
}

export function chatToolWrites(accountId: string, fan: string, qc: QueryClient): ChatToolWrites {
  const f = encodeURIComponent(fan);
  const refresh = <T,>(r: T) => {
    void afterChatWrite(qc, accountId);
    return r;
  };
  const opts = { accountId };
  return {
    rename: (name) => relay.put(`/api/of/v2/subscriptions/${f}/custom-name`, { name }, opts).then(refresh),
    note: (text) => relay.put(`/api/of/v2/subscriptions/${f}/note`, { note: text }, opts).then(refresh),
    list: (id, on) => (on ? relay.post(`/api/of/v2/lists/${encodeURIComponent(id)}/users/${f}`, undefined, opts) : relay.delete(`/api/of/v2/lists/${encodeURIComponent(id)}/users/${f}`, opts)).then(refresh),
    discount: (discount, period) => putFanDiscount(accountId, fan, discount, period).then(refresh),
    // Without ack=false&hide=false the Relay's restrict sends the fan "." and hides the chat; OF's Restrict does neither.
    restrict: (on) => (on ? relay.post(`/api/of/v2/users/${f}/restrict?ack=false&hide=false`, undefined, opts) : relay.delete(`/api/of/v2/users/${f}/restrict?unhide=false`, opts)).then(refresh),
    block: (on) => (on ? relay.post(`/api/of/v2/users/${f}/block`, undefined, opts) : relay.delete(`/api/of/v2/users/${f}/block`, opts)).then(refresh),
  };
}
