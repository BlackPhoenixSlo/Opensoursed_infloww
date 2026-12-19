export interface RelaySocket {
  url: string;
  readyState: number;
  emit(type: string, lastEventId: string, data?: string): void;
}

interface Sent { seq: number | null; type: string; account: string; data: Record<string, unknown> }

export interface FakeRelayOpts {
  accounts?: readonly string[];
  cell?: { cell: string; data_gen: number };
}

export const RING_MAX = 256;
export const MONEY = new Set(["tip", "tips", "purchase", "purchases", "paided_message", "paided_post"]);
export const UNRINGED = new Set(["chat_bumped", "chat_typing"]);
export const ANY_SCOPE = new Set(["creator_warmed", "creator_refreshed", "chat_read_changed", "chat_restrict_changed",
  "chat_responded", "transaction_recorded", "purchase_notified", "toasts", "chat_bumped", "notif_counts_changed",
  "chat_queue_update", "chat_queue_finish"]);

export const moneyToast = (n: number) => ({ n, toasts: [{ type: "tip" }] });

const isMoney = (e: Sent) => e.type === "toasts" && Array.isArray(e.data.toasts)
  && e.data.toasts.some((t: { type?: unknown }) => MONEY.has(String(t?.type)));
const anyScope = (e: Sent) => ANY_SCOPE.has(e.type) && (e.type !== "toasts" || isMoney(e));
const SUBSCRIBED = new Set(["subscribed", "subscriber", "subscription"]);
const idleMoney = (e: Sent) => e.type === "purchase_notified"
  || (e.type === "api2_chat_message" && (e.data.api2_chat_message as { isTip?: unknown } | undefined)?.isTip === true)
  || (e.type === "chat_bumped" && (e.data.chat_bumped as { is_tip?: unknown } | undefined)?.is_tip === true)
  || (e.type === "toasts" && Array.isArray(e.data.toasts)
    && e.data.toasts.some((t: { type?: unknown }) => MONEY.has(String(t?.type)) || SUBSCRIBED.has(String(t?.type).toLowerCase())));

export function fakeRelay(epoch = "e1", opts: FakeRelayOpts = {}) {
  const rings = new Map<string, Sent[]>();
  const evicted = new Map<string, number>();
  const evictedAny = new Map<string, number>();
  const joined = new Set<RelaySocket>();
  let seq = 0;
  const head = () => `${epoch}.${seq}`;
  const scopeOf = (s: RelaySocket) => new URL(s.url, "http://relay").searchParams.get("scope") ?? "";
  const granted = (account: string) => opts.accounts === undefined || opts.accounts.includes(account);
  const seesKey = (scope: string, account: string, any: boolean) => {
    if (scope !== "all" && scope !== `model:${account}`
      && !(any && (scope === "badges" || scope === "money" || (scope.startsWith("model:") && opts.accounts !== undefined)))) return false;
    return granted(account);
  };
  const sees = (s: RelaySocket, e: Sent) => scopeOf(s) === "money"
    ? idleMoney(e) && seesKey("money", e.account, true)
    : seesKey(scopeOf(s), e.account, anyScope(e));
  const send = (s: RelaySocket, e: Sent) =>
    s.emit(e.type, e.seq === null ? "" : `${epoch}.${e.seq}`, JSON.stringify({ ...e.data, __account_id: e.account }));
  const resync = (s: RelaySocket) => {
    if (!opts.cell) return s.emit("resync", "", "{}");
    const one = scopeOf(s).startsWith("model:") ? scopeOf(s).slice("model:".length) : null;
    const accounts = one !== null && granted(one) ? [one] : [...(opts.accounts ?? [])].sort();
    s.emit("resync", "", JSON.stringify({ accounts, ...opts.cell }));
  };
  const replay = (s: RelaySocket, cursor: string) => {
    const [at, n] = [cursor.slice(0, cursor.indexOf(".")), cursor.slice(cursor.indexOf(".") + 1)];
    const since = /^\d+$/.test(n) && cursor.includes(".") ? Number(n) : NaN;
    if (Number.isNaN(since) || at !== epoch || since > seq) return resync(s);
    const scope = scopeOf(s);
    let gap = false;
    const missed: Sent[] = [];
    for (const [key, ring] of rings) {
      const cut = seesKey(scope, key, false) ? evicted : seesKey(scope, key, true) ? evictedAny : null;
      if (cut === null) continue;
      if ((cut.get(key) ?? 0) > since) gap = true;
      missed.push(...ring.filter((e) => e.seq! > since && sees(s, e)));
    }
    if (gap) resync(s);
    for (const e of missed.sort((a, b) => a.seq! - b.seq!)) send(s, e);
  };
  const ping = (s: RelaySocket, data: Record<string, unknown>) =>
    s.emit("ping", head(), JSON.stringify({ ...data, id: head() }));
  return {
    accept(s: RelaySocket) {
      const cursor = new URL(s.url, "http://relay").searchParams.get("last_event_id");
      if (cursor) replay(s, cursor);
      ping(s, {});
      joined.add(s);
    },
    ping() {
      for (const s of joined) if (s.readyState === 1) ping(s, { ts: Date.now() / 1000 });
    },
    head,
    publish(type: string, account: string, data: Record<string, unknown> = {}) {
      const e: Sent = { seq: UNRINGED.has(type) ? null : ++seq, type, account, data };
      if (e.seq !== null) {
        const ring = rings.get(account) ?? [];
        if (ring.length === RING_MAX) {
          const dropped = ring.shift()!;
          evicted.set(account, dropped.seq!);
          if (anyScope(dropped) || idleMoney(dropped)) evictedAny.set(account, dropped.seq!);
        }
        rings.set(account, [...ring, e]);
      }
      for (const s of joined) if (s.readyState === 1 && sees(s, e)) send(s, e);
    },
  };
}
