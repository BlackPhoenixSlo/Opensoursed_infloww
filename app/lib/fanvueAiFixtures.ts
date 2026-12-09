import { MANAGER_AI_ROUTES, managerAiRoute, type AiRouteKey } from "@/lib/fanvueAiRoutes";
import type { FanInsights } from "@/hooks/useFanInsights";
import type { AiFolderPlan } from "@/hooks/useVaultCache";
import type { Tile } from "@/components/vault/vaultManageActions";
import type { FanRecord } from "@/lib/relayTypes";

export const FIXTURE_AI_PROFILE_NOTE = "Fixture profile note: likes slow mornings and long walks.";
export const FIXTURE_COPILOT_LINES = ["fixture reply one", "fixture reply two", "fixture reply three"];
export const FIXTURE_SCRIPT_DRAFT = "fixture script step draft";
export const FIXTURE_VAULT_AI_DESCRIPTION = "Fixture AI description of a sunlit kitchen photo.";
export const FIXTURE_VAULT_AI_TAGS = ["fixture-kitchen", "fixture-sunlight", "fixture-apron"];
export const FIXTURE_AI_FOLDER = "AI-fixture tease 10";

const FAN_RECORD = {
  account_id: "fv-a", fan_id: "700000000000001", of_username: null, of_display_name: null, avatar_url: null,
  custom_nickname: null, generated_nickname: null, real_name: null, his_age: "31", home_country: "Fixtureland",
  home_city: "Sample City", hobbies: null, fetishes: null, self_description: null, description: null, notes: null, tags: [],
  lifetime_spend_cents: 0, bought_amount: 0, subscription_status: null, subscribed_at: null, last_message_received_at: null,
  source: "fixture", is_followed: false, language: "en", language_source: "auto", occupation: "Fixture job",
  created_at: null, updated_at: null,
  profile: { rich_note: FIXTURE_AI_PROFILE_NOTE, short_bio: null, nickname: null, q: [], tease: [], last_generated_at: null },
} satisfies FanRecord;

const INSIGHTS: FanInsights = {
  spending_power: { label: "Fixture high", spend_30d_cents: 12_000, population: 40 },
  chargeback_risk: { label: "Fixture low", pct: 0, paid_cents: 12_000, reversed_cents: 0, currency: "USD" },
  ppv_recent: { count: 4, bought: 3, buy_rate_pct: 75, highest_cents: 2_500, lowest_cents: 500, currency: "USD" },
};

const VAULT_ITEMS: { list: Tile[]; hasMore: boolean; source: string } = {
  hasMore: false,
  source: "fixture",
  list: [
    {
      id: 700000000200001, type: "photo", createdAt: "2026-11-14T12:00:00.123Z",
      _ai: {
        describe_status: "done", description: FIXTURE_VAULT_AI_DESCRIPTION, video_description: null,
        tags: FIXTURE_VAULT_AI_TAGS, explicitness_tier: "suggestive", suggested_caption: "fixture caption",
        suggested_price_cents: 1_000, suggested_script: null,
        fields: { clothing_state: "fixture apron", position: "standing", primary_folder: "fixture tease" },
      },
    },
    {
      id: 700000000200004, type: "video", createdAt: "2026-11-11T12:00:00.123Z",
      _ai: {
        describe_status: "done", description: null, video_description: "Fixture AI clip description.",
        tags: ["fixture-clip"], explicitness_tier: "safe", suggested_price_cents: null,
      },
    },
  ],
};

const FOLDER_PLAN = {
  account_id: "fv-a", keep: 2, solo: false, topics: [], split: true, shoots_found: 1,
  folders: [{
    name: FIXTURE_AI_FOLDER, source: "lane", purpose: "fixture lane", size: 2, kinds: { photo: 1, video: 1 },
    tiers: { suggestive: 1, sfw: 1 }, closes_on_own: 0, solo: false, solo_of: null, change: "new",
    items: [
      { media_id: 700000000200001, kind: "photo", manual_order: 1, score: 0.9, tier: "suggestive", closes: false, clothing_state: "fixture apron" },
      { media_id: 700000000200004, kind: "video", manual_order: 2, score: 0.8, tier: "sfw", closes: false, clothing_state: "fixture dress" },
    ],
  }],
  topic_catalogue: [], jev: { items: 2, with_jev: 0 },
  changes: { create: 1, keep: 0, retire: 0, retire_on_of: 0, retired: [] }, dupes_collapsed: [],
  summary: { folders: 1, scripts: 0, lanes: 1, solo_cuts: 0, topics: 0, unique_media: 2, memberships: 2, dupes_collapsed: 0 },
  solo_coverage: null, flags: { stills: 1, flagged: 1, missing: 0, ready: true },
} satisfies AiFolderPlan;

export type AiFailure = { status: number; detail: string };
export type AiOutcome = AiFailure | "pending" | { body: unknown } | { respond: (url: URL, sent: unknown) => unknown };
export type AiOverrides = Partial<Record<AiRouteKey, AiOutcome>>;
export type AiCall = { key: AiRouteKey; method: string; url: string; body: unknown };

type Edits = Map<number, Record<string, unknown>>;

function bodyFor(key: AiRouteKey, url: URL, sent: unknown, edits: Edits): unknown {
  switch (key) {
    case "copilot": return { mode: (sent as { mode?: string } | null)?.mode ?? "casual", suggestions: FIXTURE_COPILOT_LINES };
    case "fanRecord": return FAN_RECORD;
    case "fanInsights": return INSIGHTS;
    case "scriptSuggest": return { text: FIXTURE_SCRIPT_DRAFT, script_id: "S1", next_step: 2 };
    case "vaultItems":
      return { ...VAULT_ITEMS, list: VAULT_ITEMS.list.map((t) => (edits.has(t.id) ? { ...t, _ai: { ...t._ai, ...edits.get(t.id) } } : t)) };
    case "vaultItemEdit": {
      const id = Number(url.pathname.split("/").pop());
      const fields = (sent as { fields?: Record<string, unknown> } | null)?.fields ?? {};
      const tags = typeof fields.tags === "string" ? { tags: fields.tags.split(",").map((t) => t.trim()).filter(Boolean) } : {};
      edits.set(id, { ...edits.get(id), ...fields, ...tags });
      const ai = VAULT_ITEMS.list.find((t) => t.id === id)?._ai;
      return { item: { media_id: id, id, ...ai, ...edits.get(id) }, locked: Object.keys(fields) };
    }
    case "vaultFolderPlan": return FOLDER_PLAN;
    case "fullAiMode": return { mode: "off", off_switch: false, blockers: [] };
    case "appliedSettings": return { messaging: { ai_translation: true } };
  }
}

const KEYS = Object.keys(MANAGER_AI_ROUTES) as AiRouteKey[];

export const PERF_INGEST = "/admin/perflog/ingest";

export function aiFixtureFetch(overrides: AiOverrides = {}) {
  const outside: string[] = [];
  const calls: AiCall[] = [];
  const edits: Edits = new Map();
  const json = (body: unknown, status = 200) =>
    new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
  const fetch = async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
    const method = (init?.method ?? (input instanceof Request ? input.method : undefined) ?? "GET").toUpperCase();
    if (url === PERF_INGEST) return new Response(null, { status: 204 });
    const route = managerAiRoute(method, url);
    const key = route && KEYS.find((k) => (MANAGER_AI_ROUTES[k] as readonly unknown[]).includes(route));
    if (!key) {
      outside.push(`${method} ${url}`);
      throw new Error(`a Manager page called fetch outside FanvueReads and the AI allow-list: ${method} ${url}`);
    }
    const sent = typeof init?.body === "string" ? JSON.parse(init.body) : null;
    calls.push({ key, method, url, body: sent });
    const o = overrides[key];
    if (o === "pending") return new Promise<Response>(() => {});
    const at = new URL(url, "http://fixture.invalid");
    if (o && "body" in o) return json(o.body);
    if (o && "respond" in o) return json(o.respond(at, sent));
    if (o) return json({ detail: o.detail }, o.status);
    return json(bodyFor(key, at, sent, edits));
  };
  return { fetch, outside, calls };
}
