import type {
  SmartField, SmartOp, SmartPreview, SmartRule, SmartRules, SmartScope, SmartTimeframe,
} from "@/hooks/useSmartLists";
import { errText } from "@/lib/errText";
import type { AccountPlatform } from "@/lib/platformTable";
import { plainRefusal, platformRefusalText } from "@/lib/refusalDetail";

export type Kind = "money" | "days" | "count" | "date" | "enum" | "tag";

export interface FieldDef {
  field: SmartField;
  label: string;
  group: string;
  kind: Kind;
  scoped?: boolean;
  timeframe?: boolean;
}

export const FIELD_DEFS: FieldDef[] = [
  { field: "lifetime_spend",       group: "Spend", label: "Lifetime spend (OnlyFans total)", kind: "money" },
  { field: "total_spend",          group: "Spend", label: "Total spend",              kind: "money", scoped: true, timeframe: true },
  { field: "ppv_spend",            group: "Spend", label: "Messages / PPV spend",     kind: "money", scoped: true, timeframe: true },
  { field: "tips_spend",           group: "Spend", label: "Tips spend",               kind: "money", scoped: true, timeframe: true },
  { field: "subscription_spend",   group: "Spend", label: "Subscription spend",       kind: "money", scoped: true, timeframe: true },
  { field: "highest_spend",        group: "Spend", label: "Highest single purchase",  kind: "money", scoped: true, timeframe: true },
  { field: "last_spend_amount",    group: "Spend", label: "Last purchase amount",     kind: "money", scoped: true },
  { field: "recent_spend",         group: "Spend", label: "Spend in the last N days", kind: "money" },
  { field: "last_purchase_at",          group: "Activity", label: "Last purchase",            kind: "date", scoped: true },
  { field: "last_ppv_purchased_at",     group: "Activity", label: "Last PPV purchased",       kind: "date", scoped: true },
  { field: "last_tip_at",               group: "Activity", label: "Last tip",                 kind: "date", scoped: true },
  { field: "last_message_sent_at",      group: "Activity", label: "Last message sent",        kind: "date" },
  { field: "last_message_received_at",  group: "Activity", label: "Last message from fan",    kind: "date" },
  { field: "last_manual_message_at",    group: "Activity", label: "Last manual message sent", kind: "date" },
  { field: "unreplied",                 group: "Activity", label: "Waiting on reply",         kind: "enum" },
  { field: "last_online_at",            group: "Activity", label: "Last seen online",         kind: "date" },
  { field: "has_messaged_us",           group: "Activity", label: "Has messaged us",          kind: "enum" },
  { field: "ignored_ppvs",              group: "Activity", label: "Ignored recent PPVs",      kind: "count" },
  { field: "last_active_days",          group: "Activity", label: "Days since active",        kind: "days" },
  { field: "idle_days",                 group: "Activity", label: "Last purchase, message or subscribe", kind: "date" },
  { field: "status",               group: "Subscription", label: "Subscription status", kind: "enum" },
  { field: "renew",                group: "Subscription", label: "Auto-renew",        kind: "enum" },
  { field: "sub_start",            group: "Subscription", label: "Subscribed",        kind: "date" },
  { field: "expires_at",           group: "Subscription", label: "Subscription expires", kind: "date" },
  { field: "resubscribed_at",      group: "Subscription", label: "Resubscribed",      kind: "date" },
  { field: "tag",                  group: "Tags", label: "Tag",                      kind: "tag" },
];

export const ENUM_VALUES: Partial<Record<SmartField, string[]>> = {
  status: ["active", "expired"],
  renew: ["on", "off"],
  has_messaged_us: ["yes", "no"],
  unreplied: ["yes", "no"],
};

const NUMERIC_OPS: SmartOp[] = [">=", "<=", ">", "<", "==", "!=", "between"];

export type FieldHold = { reason: string; code: string };
export type FieldHolds = Partial<Record<SmartField, FieldHold>>;

export type CapabilityHolds = { renewal_state?: boolean; online_subscribers?: boolean };

const FIELD_CAP: Partial<Record<SmartField, keyof CapabilityHolds>> = {
  renew: "renewal_state",
  expires_at: "renewal_state",
  last_online_at: "online_subscribers",
};

const FIELD_LACK: Partial<Record<SmartField, string>> = {
  renew: "platform_lacks:renewal_state",
  expires_at: "platform_lacks:renewal_state",
  last_online_at: "platform_lacks:online_subscribers",
};

export function fieldHolds(held: CapabilityHolds, platform: AccountPlatform | null): FieldHolds {
  const out: FieldHolds = {};
  for (const f of FIELD_DEFS) {
    const cap = FIELD_CAP[f.field];
    const code = FIELD_LACK[f.field];
    if (cap && code && held[cap]) {
      out[f.field] = { code, reason: platformRefusalText(`${f.label}: not on this platform`, platform) };
    }
  }
  return out;
}

export const rulesHold = (rows: readonly { field: SmartField }[], holds: FieldHolds): FieldHold | null =>
  rows.map((r) => holds[r.field]).find((h) => h !== undefined) ?? null;

export function failureOf(e: unknown, fallback: string, platform: AccountPlatform | null): { message: string; code: string | null } {
  const r = plainRefusal(e, platform);
  return r ? { message: r.text, code: r.code } : { message: errText(e, fallback), code: null };
}

export const lifetimeSpendLabel = (platform: string) => `Lifetime spend (${platform} total)`;

export const fieldLabel = (d: FieldDef, platform: string) =>
  d.field === "lifetime_spend" ? lifetimeSpendLabel(platform) : d.label;

export function defOf(field: SmartField): FieldDef {
  return FIELD_DEFS.find((f) => f.field === field) ?? FIELD_DEFS[0];
}

export function opsFor(field: SmartField): SmartOp[] {
  const k = defOf(field).kind;
  if (k === "money" || k === "days" || k === "count") return NUMERIC_OPS;
  if (k === "date") {
    return field === "expires_at"
      ? ["within_next", "within_last", "more_than", "between"]
      : ["within_last", "more_than", "between"];
  }
  if (k === "enum") return ["==", "!="];
  return ["has", "not_has"];
}

export interface RuleUI {
  field: SmartField; op: SmartOp; value: string; value2: string; days: string;
  scope: SmartScope; timeframe: SmartTimeframe;
}

export const EMPTY_RULE: RuleUI = {
  field: "lifetime_spend", op: ">=", value: "100", value2: "", days: "30",
  scope: "creator", timeframe: "all",
};

function defaultValue(field: SmartField): string {
  const k = defOf(field).kind;
  if (k === "enum") return ENUM_VALUES[field]![0];
  if (k === "tag") return "";
  if (k === "count") return "3";
  return k === "money" ? "100" : "30";
}

export function toUI(r: SmartRule): RuleUI {
  const money = defOf(r.field).kind === "money";
  const show = (v: unknown) => String(money ? Number(v) / 100 : v ?? "");
  const pair = Array.isArray(r.value) ? r.value : null;
  return {
    field: r.field, op: r.op,
    value: pair ? show(pair[0]) : show(r.value),
    value2: pair ? show(pair[1]) : "",
    days: String(r.days ?? 30),
    scope: r.scope ?? "creator",
    timeframe: r.timeframe ?? "all",
  };
}

export function fromUI(r: RuleUI): SmartRule {
  const d = defOf(r.field);
  if (d.kind === "enum" || d.kind === "tag") return { field: r.field, op: r.op, value: r.value };
  const num = (s: string) =>
    d.kind === "money" ? Math.round(Number(s || 0) * 100)
      : d.kind === "count" ? Math.max(0, Math.round(Number(s || 0)))
        : Number(s || 0);
  const out: SmartRule = {
    field: r.field, op: r.op,
    value: r.op === "between" ? [num(r.value), num(r.value2)] : num(r.value),
  };
  if (d.scoped) out.scope = r.scope;
  if (d.timeframe) out.timeframe = r.timeframe;
  if (r.field === "recent_spend") out.days = Math.max(1, Math.round(Number(r.days || 30)));
  return out;
}

const isNum = (v: string) => Number.isFinite(Number(v));

export function validateRule(r: RuleUI): string | null {
  const kind = defOf(r.field).kind;
  if (kind === "enum" || kind === "tag") return null;
  const lo = r.value.trim(), hi = r.value2.trim();
  if (r.op === "between") {
    if (!lo || !hi) return "Enter both bounds";
    if (!isNum(lo) || !isNum(hi)) return "Bounds must be numbers";
    if (kind === "count" && (Number(lo) < 0 || Number(hi) < 0)) return "Count cannot be negative";
    if (Number(hi) < Number(lo)) return "The upper bound must be at least the lower one";
  } else {
    if (!lo) return "Enter a value";
    if (!isNum(lo)) return "The value must be a number";
    if (kind === "count" && Number(lo) < 0) return "Count cannot be negative";
  }
  if (r.field === "recent_spend" && !(r.days.trim() && isNum(r.days))) return "Enter the number of days";
  return null;
}

export interface EditorState {
  name: string;
  nameErr: boolean;
  match: "all" | "any";
  rows: RuleUI[];
  // A preview or error answer for an older rev is dropped, never shown.
  rev: number;
  preview: SmartPreview | null;
  err: string | null;
  errCode: string | null;
}

export interface EditorPreset {
  name: string;
  hint: string;
  rules: SmartRules;
}

export const EDITOR_PRESETS: EditorPreset[] = [
  {
    name: "New sub, never chatted",
    hint: "Active, subscribed ≤ 7 days ago, never messaged",
    rules: {
      match: "all",
      rules: [
        { field: "status", op: "==", value: "active" },
        { field: "sub_start", op: "within_last", value: 7 },
        { field: "has_messaged_us", op: "==", value: "no" },
      ],
    },
  },
  {
    name: "Whale gone silent",
    hint: "Lifetime $500+, no reply in 14+ days",
    rules: {
      match: "all",
      rules: [
        { field: "lifetime_spend", op: ">=", value: 50000 },
        { field: "last_active_days", op: ">", value: 14 },
      ],
    },
  },
  {
    name: "Tipped last 48h",
    hint: "Tipped in the last 2 days",
    rules: {
      match: "all",
      rules: [{ field: "last_tip_at", op: "within_last", value: 2, scope: "creator" }],
    },
  },
  {
    name: "Ignored 3+ PPVs",
    hint: "3 or more unpaid recent PPVs",
    rules: {
      match: "all",
      rules: [{ field: "ignored_ppvs", op: ">=", value: 3 }],
    },
  },
  {
    name: "Active buyers (30d)",
    hint: "Purchased a PPV in the last 30 days",
    rules: {
      match: "all",
      rules: [{ field: "last_ppv_purchased_at", op: "within_last", value: 30, scope: "creator" }],
    },
  },
];

export type Action =
  | { type: "name"; name: string }
  | { type: "saveRefused"; reason: SaveRefusal }
  | { type: "applyPreset"; preset: EditorPreset }
  | { type: "match"; match: "all" | "any" }
  | { type: "field"; i: number; field: SmartField }
  | { type: "row"; i: number; patch: Partial<Omit<RuleUI, "field">> }
  | { type: "add" }
  | { type: "remove"; i: number }
  | { type: "previewed"; rev: number; data: SmartPreview }
  | { type: "previewFailed"; rev: number; message: string; code?: string | null }
  | { type: "start" }
  | { type: "saveFailed"; message: string; code?: string | null };

export function initEditor(name: string, rules: SmartRules | null): EditorState {
  return {
    name, nameErr: false,
    match: rules?.match ?? "all",
    rows: rules?.rules?.length ? rules.rules.map(toUI) : [{ ...EMPTY_RULE }],
    rev: 0, preview: null, err: null, errCode: null,
  };
}

const edited = (s: EditorState, patch: Partial<Pick<EditorState, "rows" | "match">>): EditorState =>
  ({ ...s, ...patch, rev: s.rev + 1, preview: null, err: null, errCode: null });

export function rulesReducer(s: EditorState, a: Action): EditorState {
  switch (a.type) {
    case "name":
      return { ...s, name: a.name, nameErr: false };
    case "saveRefused":
      return a.reason === "name" && !s.nameErr ? { ...s, nameErr: true } : s;
    case "applyPreset":
      return edited(
        { ...s, name: a.preset.name, nameErr: false },
        { match: a.preset.rules.match, rows: a.preset.rules.rules.map(toUI) },
      );
    case "match":
      return a.match === s.match ? s : edited(s, { match: a.match });
    case "field":
      return edited(s, { rows: s.rows.map((r, j) => (j === a.i
        ? { ...r, field: a.field, op: opsFor(a.field)[0], value: defaultValue(a.field), value2: "" }
        : r)) });
    case "row":
      return edited(s, { rows: s.rows.map((r, j) => (j === a.i ? { ...r, ...a.patch } : r)) });
    case "add":
      return edited(s, { rows: [...s.rows, { ...EMPTY_RULE }] });
    case "remove":
      return edited(s, { rows: s.rows.filter((_, j) => j !== a.i) });
    case "previewed":
      return a.rev === s.rev ? { ...s, preview: a.data, err: null, errCode: null } : s;
    case "previewFailed":
      return a.rev === s.rev ? { ...s, err: a.message, errCode: a.code ?? null } : s;
    case "start":
      return s.err === null ? s : { ...s, err: null, errCode: null };
    case "saveFailed":
      return { ...s, err: a.message, errCode: a.code ?? null };
  }
}

export const rulesValid = (s: Pick<EditorState, "rows">): boolean => s.rows.every((r) => validateRule(r) === null);

export type SaveRefusal = "name" | "rules";

export const saveRefusal = (s: Pick<EditorState, "name" | "rows">): SaveRefusal | null =>
  !s.name.trim() ? "name" : rulesValid(s) ? null : "rules";

export const buildRules = (s: Pick<EditorState, "match" | "rows">): SmartRules =>
  ({ match: s.match, rules: s.rows.map(fromUI) });
