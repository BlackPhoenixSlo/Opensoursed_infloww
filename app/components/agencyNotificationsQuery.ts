"use client";

import { useQuery } from "@tanstack/react-query";

import { useChatter } from "@/contexts/ChatterContext";
import { useUser } from "@/contexts/UserContext";
import { CONSENT_FIX_HREF } from "@/lib/chatSlots";
import { ssePoll } from "@/lib/events";
import { relay } from "@/lib/relay";

export const AGENCY_NOTIFICATIONS_KEY = ["agency-notifications"] as const;

export interface AgencyNotification {
  id: number;
  kind: string;
  text: string;
  account_id: string | null;
  employee_id: number | null;
  data: unknown;
  created_at: string;
  read: boolean;
}

export interface AgencyListResp {
  notifications: AgencyNotification[];
  unread: number;
  pinned: AgencyNotification[];
}

function isDeadSessionError(err: unknown): boolean {
  const status = typeof err === "object" && err !== null ? (err as { status?: unknown }).status : undefined;
  return status === 401 || status === 403;
}

export function useAgencyList(enabled: boolean) {
  return useQuery<AgencyListResp>({
    queryKey: AGENCY_NOTIFICATIONS_KEY,
    queryFn: () => relay.get<AgencyListResp>("/admin/agency-notifications?limit=30"),
    // eslint-disable-next-line local/no-fixed-polling -- ssePoll cadence, stopped once the session is dead
    refetchInterval: (q) => (isDeadSessionError(q.state.error) ? false : ssePoll(300_000, 60_000)()),
    retry: (failures, err) => failures < 1 && !isDeadSessionError(err),
    staleTime: 30_000,
    enabled,
  });
}

function useOwnerList() {
  const { user } = useUser();
  const { chatter } = useChatter();
  const owner = !!user && !chatter;
  return { owner, q: useAgencyList(owner) };
}

export function useAgencyUnread(): number | null {
  const { owner, q } = useOwnerList();
  return owner ? (q.data?.unread ?? 0) : null;
}

const NO_ROWS: AgencyNotification[] = [];

export function useAgencyPinned(): AgencyNotification[] {
  const { owner, q } = useOwnerList();
  return (owner && q.data?.pinned) || NO_ROWS;
}

export function consentFixHref(accountId: string | null): string | null {
  return accountId ? CONSENT_FIX_HREF(accountId) : null;
}

export function pinnedName(n: AgencyNotification): string {
  const name = (n.data as { name?: unknown } | null)?.name;
  return typeof name === "string" && name ? name : (n.account_id ?? "a creator");
}
