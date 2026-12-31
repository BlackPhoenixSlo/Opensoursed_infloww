export type FanBumps = Readonly<Record<string, number>>;

export interface RosterBumps {
  pending: Readonly<Record<string, FanBumps>>;
  seen: readonly string[];
}

export const EMPTY_BUMPS: RosterBumps = { pending: {}, seen: [] };
export const SEEN_MAX = 500;

export type Action =
  | { type: "bumped"; accountId: string; fanId: string; messageId: string; wasUnread: boolean | null; at: number }
  | { type: "fanCleared"; accountId: string; fanId: string | null }
  | { type: "settled"; accountIds: readonly string[] | null; since: number }
  | { type: "reset"; accountIds?: readonly string[] | null };

export function parseBump(body: unknown, accountId: string | undefined, at: number): Action | null {
  const b = (body ?? {}) as { fan_id?: unknown; message_id?: unknown; was_unread?: unknown };
  if (!accountId || typeof b.fan_id !== "string" || !b.fan_id || typeof b.message_id !== "string") return null;
  const wasUnread = typeof b.was_unread === "boolean" ? b.was_unread : null;
  return { type: "bumped", accountId, fanId: b.fan_id, messageId: `${accountId}:${b.message_id}`, wasUnread, at };
}

function withFans(s: RosterBumps, accountId: string, fans: FanBumps): RosterBumps {
  const pending = { ...s.pending };
  if (Object.keys(fans).length) pending[accountId] = fans;
  else delete pending[accountId];
  return { ...s, pending };
}

export function rosterBumpsReducer(s: RosterBumps, a: Action): RosterBumps {
  switch (a.type) {
    case "bumped": {
      if (s.seen.includes(a.messageId)) return s;
      const seen = [...s.seen, a.messageId].slice(-SEEN_MAX);
      const fans = s.pending[a.accountId] ?? {};
      if (a.wasUnread === true || a.fanId in fans) return { ...s, seen };
      return withFans({ ...s, seen }, a.accountId, { ...fans, [a.fanId]: a.at });
    }
    case "fanCleared": {
      const fans = s.pending[a.accountId];
      if (!fans) return s;
      if (a.fanId === null) return withFans(s, a.accountId, {});
      if (!(a.fanId in fans)) return s;
      const rest = { ...fans };
      delete rest[a.fanId];
      return withFans(s, a.accountId, rest);
    }
    case "settled": {
      let next = s;
      for (const aid of a.accountIds ?? Object.keys(s.pending)) {
        const fans = next.pending[aid];
        if (!fans) continue;
        const kept = Object.fromEntries(Object.entries(fans).filter(([, at]) => at > a.since));
        if (Object.keys(kept).length !== Object.keys(fans).length) next = withFans(next, aid, kept);
      }
      return next;
    }
    case "reset": {
      if (!a.accountIds) return Object.keys(s.pending).length ? { ...s, pending: {} } : s;
      let next = s;
      for (const aid of a.accountIds) if (next.pending[aid]) next = withFans(next, aid, {});
      return next;
    }
  }
}

export const pendingCount = (s: Pick<RosterBumps, "pending"> | undefined, accountId: string, since = -Infinity): number =>
  Object.values(s?.pending[accountId] ?? {}).filter((at) => at > since).length;
