import type { RevenueRow } from "@/lib/cellStats";
import type { FanvueReads, ReadName, ReadResp, RevenueParams, RevenueResp } from "@/lib/fanvueReads";
import { RelayError } from "@/lib/relay";
import type { AccountMeta } from "@/lib/relayTypes";
import chat from "@/lib/fanvue/fixtures/chat.json";
import chatMedia from "@/lib/fanvue/fixtures/chatMedia.json";
import chats from "@/lib/fanvue/fixtures/chats.json";
import earningsChart from "@/lib/fanvue/fixtures/earningsChart.json";
import fanRetention from "@/lib/fanvue/fixtures/fanRetention.json";
import folders from "@/lib/fanvue/fixtures/folders.json";
import ingestHealthJson from "@/lib/fanvue/fixtures/ingestHealth.json";
import lists from "@/lib/fanvue/fixtures/lists.json";
import listUsers from "@/lib/fanvue/fixtures/listUsers.json";
import massMessages from "@/lib/fanvue/fixtures/massMessages.json";
import me from "@/lib/fanvue/fixtures/me.json";
import messages from "@/lib/fanvue/fixtures/messages.json";
import notificationCount from "@/lib/fanvue/fixtures/notificationCount.json";
import notifications from "@/lib/fanvue/fixtures/notifications.json";
import payoutStats from "@/lib/fanvue/fixtures/payoutStats.json";
import revenue from "@/lib/fanvue/fixtures/revenue.json";
import schedules from "@/lib/fanvue/fixtures/schedules.json";
import spending from "@/lib/fanvue/fixtures/spending.json";
import subscribersChart from "@/lib/fanvue/fixtures/subscribersChart.json";
import topSpenders from "@/lib/fanvue/fixtures/topSpenders.json";
import trackingLinks from "@/lib/fanvue/fixtures/trackingLinks.json";
import vaultLists from "@/lib/fanvue/fixtures/vaultLists.json";
import vaultMedia from "@/lib/fanvue/fixtures/vaultMedia.json";

const REVENUE_SUMS = ["total_cents", "count", "net_cents", "net_missing_count", "fee_cents", "vat_cents"] as const;

function mergeRevenue(parts: { rows: RevenueRow[]; history_missing_days?: unknown[] }[]): RevenueResp {
  const byKey = new Map<string, RevenueRow>();
  for (const p of parts) {
    for (const r of p.rows ?? []) {
      const key = `${r.day ?? ""}|${r.kind ?? ""}`;
      const was = byKey.get(key);
      if (!was) byKey.set(key, { ...r });
      else for (const f of REVENUE_SUMS) if (r[f] !== undefined) was[f] = (was[f] ?? 0) + r[f];
    }
  }
  const rows = [...byKey.values()].sort((a, b) => (a.day ?? "").localeCompare(b.day ?? "")
    || b.total_cents - a.total_cents || (a.kind ?? "").localeCompare(b.kind ?? ""));
  const gaps = parts.some((p) => p.history_missing_days) ? { history_missing_days: parts.flatMap((p) => p.history_missing_days ?? []) } : {};
  return { rows, ...gaps };
}

export const FIXTURE_ACCOUNT_ID = "f1c7a5e0-0000-4000-8000-000000000001";
export const FIXTURE_ACCOUNT: AccountMeta = {
  id: FIXTURE_ACCOUNT_ID, nickname: "Serena Holt", platform: "fanvue", has_session: true, is_active: true, proxy_down: false,
};

type Bodies = { [N in ReadName]: ReadResp<N> };

const SAMPLES: Bodies = {
  me, chats, chat, messages, chatMedia, vaultLists, vaultMedia, listUsers, schedules, massMessages, notifications,
  notificationCount, revenue, payoutStats, earningsChart, topSpenders, subscribersChart, fanRetention, spending,
  ingestHealth: ingestHealthJson as ReadResp<"ingestHealth">,
  lists: lists as ReadResp<"lists">,
  folders: folders as ReadResp<"folders">,
  trackingLinks: trackingLinks as ReadResp<"trackingLinks">,
};

const EMPTY: Bodies = {
  me: {},
  chats: { list: [], hasMore: false },
  chat: { withUser: SAMPLES.chat.withUser },
  folders: { list: [], hasMore: false },
  messages: { list: [], hasMore: false },
  chatMedia: { list: [], nextLastId: null, hasMore: false },
  vaultLists: { list: [], hasMore: false },
  vaultMedia: { list: [], hasMore: false },
  lists: { list: [], hasMore: false },
  listUsers: [],
  schedules: { list: [], hasMore: false },
  massMessages: { list: [], hasMore: false },
  notifications: { list: [], hasMore: false },
  notificationCount: { all: 0, tip: 0, subscribed: 0, purchases: 0, commented: 0 },
  revenue: { rows: [] },
  payoutStats: { list: { months: {}, total: {} } },
  earningsChart: {},
  topSpenders: { users: [], hasMore: false },
  subscribersChart: { subscribes: [], subscribers: 0 },
  trackingLinks: { ...SAMPLES.trackingLinks, links: [] },
  fanRetention: { snapshots: [] },
  spending: { list: [], nextCursor: null, hasMore: false },
  ingestHealth: { ...SAMPLES.ingestHealth, accounts: [] },
};

export type FixtureState = "empty" | "loading" | "error" | { lacks: string } | "relink";
export type FixtureOverrides = Partial<Record<ReadName, FixtureState>>;

const copy = <T,>(v: T): T => JSON.parse(JSON.stringify(v)) as T;

function refusal(state: "error" | { lacks: string } | "relink"): RelayError {
  if (state === "error") return new RelayError(503, { detail: "upstream unavailable" }, "upstream unavailable");
  if (state === "relink") {
    const detail = { error: "reauth_required", message: "Reconnect Fanvue" };
    return new RelayError(502, { detail }, JSON.stringify(detail));
  }
  const detail = `platform_lacks:${state.lacks}`;
  return new RelayError(501, { detail }, detail);
}

const grossOnly = ({ net_cents: _n, net_missing_count: _m, fee_cents: _f, vat_cents: _v, ...r }: RevenueRow): RevenueRow =>
  (r.by_kind ? { ...r, by_kind: r.by_kind.map(grossOnly) } : r);

function revenueAs(d: RevenueResp, p?: RevenueParams): RevenueResp {
  const shaped = p?.group_by === "kind"
    ? mergeRevenue([{ rows: d.rows.flatMap((r) => (r.by_kind ?? []).map((k) => ({ ...k, day: null }))) }])
    : p?.by_kind ? d : { ...d, rows: d.rows.map((r) => ({ ...r, by_kind: undefined })) };
  return p?.include_net ? shaped : { ...shaped, rows: shaped.rows.map(grossOnly) };
}

export function fixtureFanvueReads(overrides: FixtureOverrides = {}): FanvueReads {
  const answer = <N extends ReadName>(name: N) => (): Promise<ReadResp<N>> => {
    const state = overrides[name];
    if (state === undefined) return Promise.resolve(copy(SAMPLES[name]));
    if (state === "empty") return Promise.resolve(copy(EMPTY[name]));
    if (state === "loading") return new Promise<never>(() => {});
    return Promise.reject(refusal(state));
  };
  return {
    me: answer("me"), chats: answer("chats"), chat: answer("chat"), folders: answer("folders"), messages: answer("messages"), chatMedia: answer("chatMedia"),
    vaultLists: answer("vaultLists"), vaultMedia: answer("vaultMedia"), lists: answer("lists"),
    listUsers: answer("listUsers"),
    schedules: answer("schedules"), massMessages: answer("massMessages"), notifications: answer("notifications"),
    notificationCount: answer("notificationCount"), revenue: (p) => answer("revenue")().then((d) => revenueAs(d, p)), payoutStats: answer("payoutStats"),
    earningsChart: answer("earningsChart"), topSpenders: answer("topSpenders"), subscribersChart: answer("subscribersChart"),
    trackingLinks: answer("trackingLinks"), fanRetention: answer("fanRetention"), spending: answer("spending"),
    ingestHealth: answer("ingestHealth"),
  };
}
