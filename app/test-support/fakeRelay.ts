export interface RelaySocket {
  url: string;
  readyState: number;
  emit(type: string, lastEventId: string, data?: string): void;
}

interface Sent { seq: number | null; type: string; account: string; data: Record<string, unknown> }

const MONEY = new Set(["tip", "tips", "purchase", "purchases", "paided_message"]);
const UNRINGED = new Set(["chat_bumped", "chat_typing"]);

export const moneyToast = (n: number) => ({ n, toasts: [{ type: "tip" }] });

const isMoney = (e: Sent) => e.type === "toasts" && Array.isArray(e.data.toasts)
  && e.data.toasts.some((t: { type?: unknown }) => MONEY.has(String(t?.type)));

export function fakeRelay(epoch = "e1") {
  const ring: Sent[] = [];
  const joined = new Set<RelaySocket>();
  let seq = 0;
  const params = (s: RelaySocket) => new URL(s.url, "http://relay").searchParams;
  const sees = (s: RelaySocket, e: Sent) => {
    const scope = params(s).get("scope");
    return scope === "all" || scope === `model:${e.account}` || isMoney(e);
  };
  const send = (s: RelaySocket, e: Sent) =>
    s.emit(e.type, e.seq === null ? "" : `${epoch}.${e.seq}`, JSON.stringify({ ...e.data, __account_id: e.account }));
  return {
    accept(s: RelaySocket) {
      const cursor = params(s).get("last_event_id");
      const [at, n] = cursor ? cursor.split(".") : [];
      if (cursor && at !== epoch) s.emit("resync", "", "{}");
      else if (cursor) for (const e of ring) if (e.seq! > Number(n) && sees(s, e)) send(s, e);
      joined.add(s);
    },
    publish(type: string, account: string, data: Record<string, unknown> = {}) {
      const ringed = !UNRINGED.has(type);
      const e = { seq: ringed ? ++seq : null, type, account, data };
      if (ringed) ring.push(e);
      for (const s of joined) if (s.readyState === 1 && sees(s, e)) send(s, e);
    },
  };
}
