import { hashKey, type QueryClient } from "@tanstack/react-query";

import { relay, type OFChatItem, type OFUserMini } from "@/lib/relay";
import { pickFanName, type FanNameSource } from "@/lib/fanName";
import { fanIdFromParam, type FanId } from "@/lib/fanId";
import { rosterSettled, rowCan, waitAccountRow, type RosterSourceLike } from "./useAccountRow";
import { avatarThumb, mergeOFUserName, ofUserNameKey, type OFUserName } from "./useOFUser";

interface UserListResp { [id: string]: OFUserMini & {
  avatarThumbs?: { c50?: string; c144?: string };
  isActive?: boolean;
  lastSeen?: string | null;
} }

export const ENRICH_TTL_MS = 10 * 60_000;

export function unenriched(ids: FanId[], accountId: string, now: number, qc: QueryClient): FanId[] {
  return ids.filter((id) => {
    const at = qc.getQueryData<OFUserName>(ofUserNameKey(accountId, id))?.enrichedAt;
    return at === undefined || now - at >= ENRICH_TTL_MS;
  });
}

export const NAMES_ROSTER_WAIT_MS = 30_000;

export async function enrichWithUsers(
  chats: OFChatItem[],
  accountId: string,
  qc: QueryClient,
  roster: RosterSourceLike,
  skipByIds = false,
): Promise<OFChatItem[]> {
  const now = Date.now();
  const missingIds: FanId[] = [];
  for (const c of chats) {
    const u = c.withUser;
    if (!u.id) continue;
    if (u.localEnriched) {
      if (unenriched([u.id], accountId, now, qc).length) mergeLocalIdentity(qc, accountId, u, now);
    } else {
      missingIds.push(u.id);
    }
  }
  if (!missingIds.length) return chats;
  const byId = await enrichIds(missingIds, accountId, qc, roster, skipByIds);
  return byId.size ? chats.map((c) => {
    const u = byId.get(c.withUser.id);
    return u ? { ...c, withUser: { ...c.withUser, ...u } } : c;
  }) : chats;
}

function mergeLocalIdentity(qc: QueryClient, accountId: string, profile: OFUserMini, now: number) {
  mergeOFUserName(qc, accountId, profile.id, (prev) => ({
    id: profile.id,
    name: profile.name,
    username: profile.username,
    avatar: profile.avatar ?? null,
    customNickname: profile.customNickname ?? prev?.customNickname ?? null,
    enrichedAt: now,
  }));
}

const enriching = new WeakMap<QueryClient, Set<string>>();

export function enrichFanIds(fanIds: readonly FanId[], accountId: string, qc: QueryClient, roster: RosterSourceLike) {
  return enrichIds(fanIds, accountId, qc, roster, false);
}

async function enrichIds(
  fanIds: readonly FanId[],
  accountId: string,
  qc: QueryClient,
  roster: RosterSourceLike,
  skipByIds: boolean,
) {
  const now = Date.now();
  const active = enriching.get(qc) ?? new Set<string>();
  enriching.set(qc, active);
  const key = (id: FanId) => hashKey(ofUserNameKey(accountId, id));
  const ids = unenriched([...new Set(fanIds)].filter(Boolean), accountId, now, qc)
    .filter((id) => !active.has(key(id)));
  for (const id of ids) active.add(key(id));
  try {
    return await fetchFanNames(ids, accountId, qc, roster, now, skipByIds);
  } finally {
    for (const id of ids) active.delete(key(id));
  }
}

async function fetchFanNames(
  ids: FanId[], accountId: string, qc: QueryClient, roster: RosterSourceLike, now: number, skipByIds: boolean,
) {
  const byId = new Map<FanId, {
    id: FanId;
    name?: string;
    username?: string;
    avatar?: string | null;
    isActive?: boolean;
    lastSeen?: string | null;
    customNickname?: string | null;
    displayName?: string | null;
    notice?: string | null;
  }>();

  if (!ids.length) return byId;

  const unanswered = new Set<FanId>();
  if (!skipByIds) {
    try {
      const qs = new URLSearchParams();
      qs.set("ids", ids.join(","));
      const local = await relay.get<{
        fans: Record<string, {
          id: number;
          name: string | null;
          username: string | null;
          avatar: string | null;
          customNickname: string | null;
        }>;
      }>(`/admin/fans/${accountId}/by-ids?${qs.toString()}`);
      for (const [k, f] of Object.entries(local.fans || {})) {
        const nid = fanIdFromParam(k);
        if (nid == null) continue;
        if (!f.name && !f.username) continue;
        const profile = {
          id: nid,
          name: f.name ?? undefined,
          username: f.username ?? undefined,
          avatar: f.avatar ?? null,
          customNickname: f.customNickname ?? null,
        };
        byId.set(nid, profile);
        mergeLocalIdentity(qc, accountId, profile, now);
      }
    } catch (err) {
      console.warn("[chats] local fans/by-ids failed", err);
      for (const id of ids) unanswered.add(id);
    }
  }

  const missing = ids.filter((id) => !byId.has(id));
  const account = missing.length ? await waitAccountRow(qc, roster, accountId, rosterSettled, NAMES_ROSTER_WAIT_MS) : null;
  if (rowCan(account, "fan_profile")) {
    unanswered.clear();
    const chunks: FanId[][] = [];
    // /users/list takes at most ~50 ids per call (OF's batch cap).
    for (let i = 0; i < missing.length; i += 50) chunks.push(missing.slice(i, i + 50));

    const fetchChunk = async (chunk: FanId[]) => {
      const qs = new URLSearchParams();
      for (const id of chunk) qs.append("ids", String(id));
      qs.set("view", "m");
      try {
        const resp = await relay.get<UserListResp>(
          `/api/of/v2/users/list?${qs.toString()}`,
          { accountId, priority: "background" },
        );
        for (const [k, u] of Object.entries(resp || {})) {
          const nid = fanIdFromParam(k);
          if (nid == null) continue;
          const profile = {
            id: nid,
            name: u.name,
            username: u.username,
            avatar: avatarThumb(u),
            // `isActive` on /users/list is exists/not banned, not live presence; OF exposes none here.
            isActive: u.isActive,
            lastSeen: u.lastSeen ?? null,
            customNickname: u.customNickname ?? null,
            displayName: u.displayName ?? null,
            notice: u.notice ?? null,
          };
          byId.set(nid, profile);
          mergeOFUserName(qc, accountId, nid, (prev) => ({
            id: nid,
            name: u.name,
            username: u.username,
            avatar: profile.avatar,
            customNickname: profile.customNickname ?? prev?.customNickname ?? null,
            displayName: profile.displayName,
            notice: profile.notice,
            enrichedAt: now,
          }));
        }
      } catch (err) {
        console.warn("[chats] enrich users/list failed", err);
        for (const id of chunk) unanswered.add(id);
      }
    };

    // Serialize enrichment batches to reduce contention with the vault picker.
    await fetchChunk(chunks[0]);
    for (let i = 1; i < chunks.length; i++) {
      await fetchChunk(chunks[i]);
    }
  }

  for (const id of missing) {
    if (account !== undefined && !byId.has(id) && !unanswered.has(id)) mergeOFUserName(qc, accountId, id, { enrichedAt: Date.now() });
  }
  return byId;
}

// Plain OF DM frames can carry only fromUser: { id }.
export function fanNameBatcher(qc: QueryClient, roster: RosterSourceLike, allowed: (accountId: string) => boolean) {
  const pending = new Map<string, Set<FanId>>();
  let timer: ReturnType<typeof setTimeout> | undefined;
  const flush = () => {
    timer = undefined;
    for (const [accountId, fans] of pending) {
      if (allowed(accountId)) void enrichFanIds([...fans], accountId, qc, roster).catch(() => {});
    }
    pending.clear();
  };
  return {
    add(accountId: string, fanId: FanId, seen: readonly (FanNameSource | null | undefined)[]) {
      if (pickFanName([...seen, qc.getQueryData<OFUserName>(ofUserNameKey(accountId, fanId))])) return;
      const fans = pending.get(accountId) ?? new Set<FanId>();
      fans.add(fanId);
      pending.set(accountId, fans);
      timer ??= setTimeout(flush, 20);
    },
    clear() {
      clearTimeout(timer);
      timer = undefined;
      pending.clear();
    },
  };
}
