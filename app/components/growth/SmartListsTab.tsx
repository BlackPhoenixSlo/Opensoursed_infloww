"use client";


import { useReducer, useRef, useState, type ReactNode } from "react";
import { Banknote, Pencil, Plus, SlidersHorizontal, Trash2, UserPlus, X } from "lucide-react";

import { Badge, ExtraTag } from "@/components/ui/primitives";
import { EmptyState, IF_TABLE, IfButton, IfInput, IfModal } from "@/components/ui/infloww";
import { errMsg, useIfConfirm } from "@/components/growth/_bits";
import { NotWiredNote, useGreyTap } from "@/components/chat/NotWired";
import {
  useSmartListsPage, useCreateSmartList, useUpdateSmartList, useDeleteSmartList,
  useSetSmartListActive, usePreviewSmartList,
  type SmartField, type SmartOp, type SmartRule, type SmartRules, type SmartList,
  type SmartScope, type SmartTimeframe,
} from "@/hooks/useSmartLists";
import {
  EDITOR_PRESETS, ENUM_VALUES, FIELD_DEFS, buildRules, defOf, failureOf, fieldHolds, fieldLabel, initEditor, opsFor, rulesHold, rulesReducer, rulesValid,
  saveRefusal, validateRule, type FieldHold, type FieldHolds,
} from "@/components/growth/smartListEditorState";
import { cn } from "@/lib/utils";
import { GrowthRailFrame } from "@/components/growth/GrowthFrame";
import { useGrowthCreator } from "@/hooks/useAccounts";
import { useAccountPlatform, useCapability } from "@/hooks/useCan";
import { capsPending } from "@/lib/capabilityPresentation";
import { DEFAULT_PLATFORM, platformRow, type AccountPlatform } from "@/lib/platformTable";
import { TableSkeleton } from "@/components/ui/Skeleton";
import { copyPlatformName, aOrAn } from "@/lib/platform";

export const smartListsAbout = (platform: string) =>
  "Saved dynamic fan lists: build the criteria once (spend / recency / subscription / tag) and reuse the list as a " +
  `mass-message audience, or sync it to ${aOrAn(platform)} list. Preview the exact count before you save.`;
export const deleteOfListLabel = (platform: string) => `Also delete the ${platform} list`;
export const syncingText = (active: number, max: number, platform: string) => `${active} / ${max} lists syncing to ${platform}`;

const SELECT_CLS =
  "h-8 rounded-md border border-border bg-transparent px-2 text-[14px] text-fg focus:outline-none focus:border-accent";

const GROUPS = ["Spend", "Activity", "Subscription", "Tags"];

const OP_LABEL: Partial<Record<SmartOp, string>> = {
  within_last: "in the last",
  more_than: "more than",
  within_next: "in the next",
  has: "has",
  not_has: "doesn't have",
};

const TIMEFRAME_LABEL: Record<SmartTimeframe, string> = {
  all: "all time", today: "today", yesterday: "yesterday", this_week: "this week",
  "7d": "last 7 days", "30d": "last 30 days", "90d": "last 90 days",
};

function describe(r: SmartRule, platform: string): string {
  const d = defOf(r.field);
  const fmt = (v: unknown) =>
    d.kind === "money" ? `$${(Number(v) / 100).toLocaleString()}` : String(v);
  const val = Array.isArray(r.value) ? `${fmt(r.value[0])}–${fmt(r.value[1])}` : fmt(r.value);
  const unit = d.kind === "date" ? (r.op === "more_than" || r.op === "between" ? " days ago" : " days") : "";
  let s = `${fieldLabel(d, platform)} ${OP_LABEL[r.op] ?? r.op} ${val}${unit}`;
  if (r.field === "recent_spend") s += ` (${r.days ?? 30}d)`;
  if (d.timeframe && r.timeframe && r.timeframe !== "all") s += ` (${TIMEFRAME_LABEL[r.timeframe]})`;
  if (d.scoped && r.scope === "org") s += " [agency]";
  return s;
}

function summarize(rules: SmartRules, platform: string): string {
  if (!rules.rules?.length) return "everyone (no filters)";
  return rules.rules.map((r) => describe(r, platform)).join(rules.match === "any" ? " OR " : " AND ");
}

const activeOnly = (r: SmartRule) =>
  r.field === "status" && ((r.op === "==" && r.value === "active") || (r.op === "!=" && r.value === "expired"));

export function includesExpired(rules: SmartRules): boolean {
  const rs = rules.rules ?? [];
  if (!rs.length) return true;
  return rules.match === "any" ? !rs.every(activeOnly) : !rs.some(activeOnly);
}


interface Preset { group: string; name: string; hint: string; rules: SmartRules }
const all = (...rules: SmartRule[]): SmartRules => ({ match: "all", rules });
const PRESETS: Preset[] = [
  { group: "Spend segments", name: "Non-spenders", hint: "Lifetime spend $0",
    rules: all({ field: "lifetime_spend", op: "==", value: 0 }) },
  { group: "Spend segments", name: "Low spenders", hint: "Lifetime $1–$99",
    rules: all({ field: "lifetime_spend", op: "between", value: [100, 9999] }) },
  { group: "Spend segments", name: "Mid spenders", hint: "Lifetime $100–$499",
    rules: all({ field: "lifetime_spend", op: "between", value: [10000, 49999] }) },
  { group: "Spend segments", name: "Whales", hint: "Lifetime $500+",
    rules: all({ field: "lifetime_spend", op: ">=", value: 50000 }) },
  { group: "Sub length", name: "Subscribed under 1 month", hint: "Active, started ≤ 30 days ago",
    rules: all({ field: "status", op: "==", value: "active" }, { field: "sub_start", op: "within_last", value: 30 }) },
  { group: "Sub length", name: "Subscribed 1–6 months", hint: "Active, started 30–180 days ago",
    rules: all({ field: "status", op: "==", value: "active" }, { field: "sub_start", op: "between", value: [30, 180] }) },
  { group: "Sub length", name: "Subscribed 6+ months", hint: "Active, started > 180 days ago",
    rules: all({ field: "status", op: "==", value: "active" }, { field: "sub_start", op: "more_than", value: 180 }) },
  { group: "Lifecycle", name: "New fans", hint: "Subscribed in the last 7 days",
    rules: all({ field: "status", op: "==", value: "active" }, { field: "sub_start", op: "within_last", value: 7 }) },
  { group: "Lifecycle", name: "Expiring soon", hint: "Expires in 7 days, auto-renew off",
    rules: all({ field: "expires_at", op: "within_next", value: 7 }, { field: "renew", op: "==", value: "off" }) },
  { group: "Lifecycle", name: "Recently expired", hint: "Expired in the last 30 days",
    rules: all({ field: "status", op: "==", value: "expired" }, { field: "expires_at", op: "within_last", value: 30 }) },
  { group: "Lifecycle", name: "Resubscribed", hint: "Came back in the last 30 days",
    rules: all({ field: "resubscribed_at", op: "within_last", value: 30 }) },
  { group: "Lifecycle", name: "Ghost audience", hint: "Active, no purchase, message or subscribe in 30+ days",
    rules: all({ field: "status", op: "==", value: "active" }, { field: "idle_days", op: "more_than", value: 30 }) },
  { group: "Smart Tags", name: "$ fans", hint: "Spent $1–$99 in the last 30 days",
    rules: all({ field: "total_spend", op: "between", value: [100, 9999], scope: "creator", timeframe: "30d" }) },
  { group: "Smart Tags", name: "$$ fans", hint: "Spent $100–$499 in the last 30 days",
    rules: all({ field: "total_spend", op: "between", value: [10000, 49999], scope: "creator", timeframe: "30d" }) },
  { group: "Smart Tags", name: "$$$ fans", hint: "Spent $500+ in the last 30 days",
    rules: all({ field: "total_spend", op: ">=", value: 50000, scope: "creator", timeframe: "30d" }) },
  ...EDITOR_PRESETS.map((p) => ({ group: "Engagement", ...p })),
];
const PRESET_GROUPS = Array.from(new Set(PRESETS.map((p) => p.group)));

function fmtWhen(iso: string | null | undefined): string {
  if (!iso) return "never";
  const d = new Date(/[zZ]|[+-]\d\d:\d\d$/.test(iso) ? iso : `${iso}Z`);
  return d.toLocaleString();
}

function SyncBadge({ l }: { l: SmartList }) {
  if (!l.is_active) return null;
  const s = l.sync_state;
  if (s === "ok") return <Badge color="ok">synced</Badge>;
  if (s === "error") return <Badge color="err">sync error</Badge>;
  if (s === "syncing") return <Badge color="info">syncing…</Badge>;
  if (s === "pending") return <Badge color="warn">catching up</Badge>;
  return <Badge color="muted">queued</Badge>;
}

const HEADS = ["List name", "Criteria", "Incl. expired", "Fans", "Actions"];

type Draft =
  | { step: "pick"; key: number }
  | { step: "edit"; key: number; editing: SmartList | null; name: string; rules: SmartRules | null };

export default function SmartListsTab({ accountId, creatorName, accountsLoading = false }: {
  accountId: string | null;
  creatorName?: string | null;
  accountsLoading?: boolean;
}) {
  const pageQ = useSmartListsPage(accountId);
  const createM = useCreateSmartList(accountId);
  const updateM = useUpdateSmartList(accountId);
  const deleteM = useDeleteSmartList(accountId);
  const activeM = useSetSmartListActive(accountId);
  const confirm = useIfConfirm();
  const alsoOf = useRef(false);
  const platform = useAccountPlatform(accountId);
  const platformName = copyPlatformName(platform);
  const renewal = useCapability(accountId, "renewal_state");
  const online = useCapability(accountId, "online_subscribers");
  const holds = fieldHolds({
    renewal_state: !capsPending(renewal) && renewal.mode !== "show",
    online_subscribers: !capsPending(online) && online.mode !== "show",
  }, platform);
  const listHost = platformRow(platform ?? DEFAULT_PLATFORM)?.label;

  const [draft, setDraft] = useState<Draft | null>(null);
  const [showPresets, setShowPresets] = useState(false);
  const [search, setSearch] = useState("");
  const [actionErr, setActionErr] = useState<{ message: string; code: string | null } | null>(null);

  const lists = pageQ.data?.lists ?? [];
  const maxActive = pageQ.data?.max_active ?? 0;
  const activeCount = lists.filter((l) => l.is_active).length;
  const needle = search.trim().toLowerCase();
  const shown = needle ? lists.filter((l) => l.name.toLowerCase().includes(needle)) : lists;

  const openPicker = () => setDraft((d) => ({ step: "pick", key: (d?.key ?? 0) + 1 }));
  const openEditor = (editing: SmartList | null, name = "", rules: SmartRules | null = null) =>
    setDraft((d) => ({ step: "edit", key: (d?.key ?? 0) + 1, editing, name: editing?.name ?? name, rules: editing?.rules ?? rules }));

  async function act(fn: () => Promise<unknown>) {
    setActionErr(null);
    try { await fn(); }
    catch (e) { setActionErr(failureOf(e, "Something went wrong. Try again", platform)); }
  }

  async function remove(l: SmartList) {
    alsoOf.current = false;
    const body: ReactNode = (
      <div className="space-y-3">
        <p>&quot;{l.name}&quot; will be deleted. Messages already sent are not affected.</p>
        {l.of_list_id != null && listHost && (
          <label className="flex items-center gap-2 text-[14px] text-fg">
            <input type="checkbox" className="h-4 w-4 accent-accent"
              onChange={(e) => { alsoOf.current = e.target.checked; }} />
            {deleteOfListLabel(listHost)}
          </label>
        )}
      </div>
    );
    if (await confirm.ask("Delete smart list?", body, "Delete")) {
      const deleteOfList = alsoOf.current && l.of_list_id != null;
      await act(() => deleteM.mutateAsync({ id: l.id, deleteOfList }));
    }
  }

  const createButton = (
    <IfButton variant="primary" icon={Plus} onClick={openPicker} disabled={!accountId} className="h-10">Create list</IfButton>
  );

  let body: ReactNode;
  if (!accountId) body = accountsLoading ? <TableSkeleton rows={5} /> : <EmptyState kind="creator" text="No creator connected yet" />;
  else if (pageQ.isLoading) body = <TableSkeleton rows={5} />;
  else if (pageQ.isError) body = <EmptyState kind="error" text={errMsg(pageQ.error, "Failed to load")} onRetry={() => void pageQ.refetch()} />;
  else if (!lists.length) body = <EmptyState text="You haven’t created a smart list yet" action={createButton} />;
  else if (!shown.length) body = <EmptyState kind="search" />;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-end gap-4">
        {maxActive > 0 && lists.length > 0 && listHost && (
          <span className="mr-auto flex items-center gap-2 text-[12px] text-fg-dim">
            {syncingText(activeCount, maxActive, listHost)} <ExtraTag />
          </span>
        )}
        <IfInput search size="xl" aria-label="Search list name" placeholder="Search list name" value={search}
          onChange={(e) => setSearch(e.target.value)} onClear={() => setSearch("")} className="w-full sm:w-[200px]" />
        <IfButton onClick={() => setShowPresets((v) => !v)} disabled={!accountId} className="h-10">Presets</IfButton>
        {createButton}
      </div>

      {showPresets && (
        <div className="space-y-3 rounded-md border border-border p-4">
          <div className="flex items-center gap-2 text-[14px] text-fg">Start from a preset <ExtraTag /></div>
          {PRESET_GROUPS.map((g) => (
            <div key={g} className="space-y-1.5">
              <div className="text-[12px] text-fg-dim">{g}</div>
              <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
                {PRESETS.filter((p) => p.group === g).map((p) => (
                  <PresetCard key={p.name} preset={p} hold={rulesHold(p.rules.rules, holds)}
                    onPick={() => { openEditor(null, p.name, p.rules); setShowPresets(false); }} />
                ))}
              </div>
            </div>
          ))}
        </div>
      )}

      {actionErr && (
        <div role="alert" data-oi-reason={actionErr.code ?? undefined} className="text-[12px] text-err">{actionErr.message}</div>
      )}

      <div>
      <div className="overflow-x-auto">
        <table aria-label="Smart lists" className={cn(IF_TABLE.table, "min-w-[720px]")}>
          <thead>
            <tr>
              {HEADS.map((h, i) => (
                <th key={h} className={cn(IF_TABLE.th, i < HEADS.length - 1 ? IF_TABLE.thDivider : IF_TABLE.fixedRightHead)}>{h}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {!body && shown.map((l) => {
              const locked = l.sync_state === "syncing";
              const full = !l.is_active && maxActive > 0 && activeCount >= maxActive;
              const held = rulesHold(l.rules.rules ?? [], holds);
              return (
                <tr key={l.id} className={IF_TABLE.row}>
                  <td className={cn(IF_TABLE.td, "font-medium")}>
                    <span className="flex items-center gap-2">{l.name}<SyncBadge l={l} /></span>
                    {l.is_active && (
                      <span className="block text-[12px] font-normal text-fg-dim">
                        Last updated {fmtWhen(l.synced_at)}
                      </span>
                    )}
                    {l.is_active && l.sync_error && (
                      <span className="block text-[12px] font-normal text-err">{l.sync_error}</span>
                    )}
                  </td>
                  <td className={cn(IF_TABLE.td, "text-fg-dim")}>{summarize(l.rules, platformName)}</td>
                  <td className={IF_TABLE.td} title={held?.reason} data-oi-reason={held?.code}>
                    {held ? "-" : includesExpired(l.rules) ? <Badge color="ok">Includes</Badge> : <Badge color="err">Excludes</Badge>}
                  </td>
                  <td className={IF_TABLE.td}>{l.is_active && l.member_count != null ? l.member_count : "-"}</td>
                  <td className={cn(IF_TABLE.td, IF_TABLE.fixedRight)}>
                    <span className="flex items-center gap-2">
                      <SyncButton l={l} hold={l.is_active ? null : held}
                        title={full ? `A maximum of ${maxActive} smart lists can sync` : undefined}
                        disabled={activeM.isPending || locked || full}
                        onClick={() => void act(() => activeM.mutateAsync({ id: l.id, active: !l.is_active }))} />
                      <button
                        type="button"
                        aria-label={`Edit ${l.name}`}
                        title="Edit"
                        disabled={locked}
                        onClick={() => openEditor(l)}
                        className="grid h-7 w-7 place-items-center rounded text-fg-dim transition-colors hover:bg-bg-elev-2 hover:text-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/40 disabled:cursor-not-allowed disabled:opacity-50"
                      >
                        <Pencil className="h-4 w-4" aria-hidden />
                      </button>
                      <button
                        type="button"
                        aria-label={`Delete ${l.name}`}
                        title="Delete"
                        disabled={locked || deleteM.isPending}
                        onClick={() => void remove(l)}
                        className="grid h-7 w-7 place-items-center rounded text-fg-dim transition-colors hover:bg-bg-elev-2 hover:text-err focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/40 disabled:cursor-not-allowed disabled:opacity-50"
                      >
                        <Trash2 className="h-4 w-4" aria-hidden />
                      </button>
                    </span>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {body && <div className="py-10">{body}</div>}
      </div>

      {draft?.step === "pick" && accountId && (
        <SmartListTypePicker
          creatorName={creatorName}
          holds={holds}
          onClose={() => setDraft(null)}
          onPick={(name, rules) => openEditor(null, name, rules)}
        />
      )}
      {draft?.step === "edit" && accountId && (
        <SmartListEditor
          key={draft.key}
          accountId={accountId}
          creatorName={creatorName?.trim() || null}
          platform={platform}
          holds={holds}
          editing={draft.editing}
          initialName={draft.name}
          initialRules={draft.rules}
          onBack={draft.editing ? undefined : openPicker}
          onClose={() => setDraft(null)}
          onSave={async (name, rules) => {
            if (draft.editing) await updateM.mutateAsync({ id: draft.editing.id, name, rules });
            else await createM.mutateAsync({ name, rules });
            setDraft(null);
          }}
        />
      )}
      {confirm.modal}
    </div>
  );
}

function SyncButton({ l, hold, title, disabled, onClick }: {
  l: SmartList; hold: FieldHold | null; title?: string; disabled: boolean; onClick: () => void;
}) {
  const tap = useGreyTap(hold?.reason, hold?.code);
  return (
    <span className="relative inline-flex">
      <IfButton variant="link" aria-label={`${l.is_active ? "Stop syncing" : "Sync"} ${l.name}`} title={title}
        disabled={disabled} onClick={onClick} {...tap.props} className={cn(hold && "cursor-not-allowed opacity-50")}>
        {l.is_active ? "Stop sync" : "Sync"}
      </IfButton>
      <NotWiredNote open={tap.open} className="right-full top-1/2 mr-2 -translate-y-1/2">{hold?.reason}</NotWiredNote>
    </span>
  );
}

function PresetCard({ preset, hold, onPick }: { preset: Preset; hold: FieldHold | null; onPick: () => void }) {
  const tap = useGreyTap(hold?.reason, hold?.code);
  return (
    <span className="relative flex">
      <button
        type="button"
        onClick={onPick}
        {...tap.props}
        className={cn("w-full rounded-md border border-border px-3 py-2 text-left",
          hold ? "cursor-not-allowed opacity-50" : "hover:border-accent")}
      >
        <div className="text-[14px] font-medium text-fg">{preset.name}</div>
        <div className="text-[12px] text-fg-dim">{preset.hint}</div>
      </button>
      <NotWiredNote open={tap.open} className="left-0 top-full mt-1">{hold?.reason}</NotWiredNote>
    </span>
  );
}

function createModalTitle(creatorName?: string | null): ReactNode {
  return creatorName
    ? <>Create smart list for <span className="text-cta">{creatorName}</span></>
    : "Create smart list";
}

const STARTER_CARDS: Array<{
  title: string;
  desc: string;
  icon: typeof Banknote;
  name: string;
  rules: SmartRules | null;
}> = [
  {
    title: "Segment by total spend",
    desc: "Group fans by their spending power",
    icon: Banknote,
    name: "",
    rules: all({ field: "lifetime_spend", op: ">=", value: 10000 }),
  },
  {
    title: "New fans",
    desc: "Group fans by how long it's been since they recently subscribed",
    icon: UserPlus,
    name: "New fans",
    rules: all({ field: "status", op: "==", value: "active" }, { field: "sub_start", op: "within_last", value: 7 }),
  },
  {
    title: "Start from scratch",
    desc: "Build custom criteria with a clean list",
    icon: SlidersHorizontal,
    name: "",
    rules: null,
  },
];

function SmartListTypePicker({
  creatorName, holds, onClose, onPick,
}: {
  creatorName?: string | null;
  holds: FieldHolds;
  onClose: () => void;
  onPick: (name: string, rules: SmartRules | null) => void;
}) {
  return (
    <IfModal
      title={createModalTitle(creatorName)}
      width={560}
      onClose={onClose}
      footer={<IfButton onClick={onClose}>Cancel</IfButton>}
    >
      <div className="space-y-5">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          {STARTER_CARDS.map((card) => {
            const Icon = card.icon;
            return (
              <button
                key={card.title}
                type="button"
                onClick={() => onPick(card.name, card.rules)}
                className="flex flex-col items-center rounded-lg border border-border bg-bg-elev-1 px-4 py-5 text-center transition-colors hover:border-accent hover:bg-bg-elev-2"
              >
                <Icon className="mb-3 h-7 w-7 text-accent" aria-hidden />
                <span className="text-[14px] font-medium text-fg">{card.title}</span>
                <span className="mt-1.5 text-[12px] leading-snug text-fg-dim">{card.desc}</span>
              </button>
            );
          })}
        </div>
        <div className="space-y-2 border-t border-border pt-4">
          <div className="flex items-center gap-2 text-[12px] text-fg-dim">
            Quick presets <ExtraTag />
          </div>
          <div role="group" aria-label="Quick presets" className="flex flex-wrap gap-1.5">
            {EDITOR_PRESETS.map((p) => {
              const pHold = rulesHold(p.rules.rules, holds);
              return (
                <button
                  key={p.name}
                  type="button"
                  title={pHold?.reason ?? p.hint}
                  disabled={!!pHold}
                  onClick={() => onPick(p.name, p.rules)}
                  className={cn(
                    "rounded-full border border-border px-2.5 py-1 text-[12px] text-fg transition-colors",
                    pHold ? "cursor-not-allowed opacity-50" : "hover:border-accent hover:text-accent",
                  )}
                >
                  {p.name}
                </button>
              );
            })}
          </div>
        </div>
      </div>
    </IfModal>
  );
}

function SmartListEditor({
  accountId, creatorName, platform, holds, editing, initialName, initialRules, onBack, onClose, onSave,
}: {
  accountId: string;
  creatorName?: string | null;
  platform: AccountPlatform | null;
  holds: FieldHolds;
  editing: SmartList | null;
  initialName: string;
  initialRules: SmartRules | null;
  onBack?: () => void;
  onClose: () => void;
  onSave: (name: string, rules: SmartRules) => Promise<void>;
}) {
  const platformName = copyPlatformName(platform);
  const previewM = usePreviewSmartList(accountId);
  const [st, dispatch] = useReducer(rulesReducer, null, () => initEditor(initialName, initialRules));
  const { name, nameErr, match, rows, err } = st;
  const [busy, setBusy] = useState(false);
  const valid = rulesValid(st);
  const hold = rulesHold(rows, holds);
  const previewTap = useGreyTap(hold?.reason, hold?.code);

  async function doPreview() {
    const rev = st.rev;
    dispatch({ type: "start" });
    try { dispatch({ type: "previewed", rev, data: await previewM.mutateAsync(buildRules(st)) }); }
    catch (e) { dispatch({ type: "previewFailed", rev, ...failureOf(e, "Preview failed", platform) }); }
  }

  async function save() {
    const reason = saveRefusal(st);
    if (reason) { dispatch({ type: "saveRefused", reason }); return; }
    dispatch({ type: "start" });
    setBusy(true);
    try { await onSave(name.trim(), buildRules(st)); }
    catch (e) {
      dispatch({ type: "saveFailed",
        ...failureOf(e, editing ? "Unable to save smart list. Try again" : "Unable to create smart list. Try again", platform) });
    }
    finally { setBusy(false); }
  }

  return (
    <IfModal
      title={editing ? "Edit smart list" : createModalTitle(creatorName)}
      width={600}
      onClose={onClose}
      footer={(
        <>
          {onBack && <IfButton onClick={onBack} className="mr-auto">Back</IfButton>}
          <IfButton onClick={onClose}>Cancel</IfButton>
          <IfButton variant="primary" onClick={() => void save()} disabled={busy || !valid}>
            {busy ? "Saving…" : editing ? "Save changes" : "Create smart list"}
          </IfButton>
        </>
      )}
    >
      <div className="space-y-5">
        <div className="space-y-2">
          <label className="block text-[14px] text-fg" htmlFor="smart-list-name">Smart list name</label>
          <IfInput id="smart-list-name" value={name} placeholder="e.g. Active whales" className="w-full"
            onChange={(e) => dispatch({ type: "name", name: e.target.value })} />
          {nameErr && <span role="alert" className="block text-[12px] text-err">This is a required field</span>}
        </div>

        <div className="space-y-3">
          <div>
            <div className="text-[14px] text-fg">Criteria</div>
            <p className="mt-1 text-[12px] text-fg-dim">
              {match === "any"
                ? "Fans who meet any of the conditions are included on the list"
                : "Fans must meet all the conditions to be included on the list"}
            </p>
          </div>
          <label className="flex items-center gap-2 text-[14px] text-fg">
            <input type="checkbox" checked={match === "any"} onChange={(e) => dispatch({ type: "match", match: e.target.checked ? "any" : "all" })}
              className="h-4 w-4 accent-accent" />
            Match any condition <ExtraTag />
          </label>

          {rows.map((r, i) => {
            const d = defOf(r.field);
            const unit = d.kind === "money" ? "$" : d.kind === "tag" ? "tag" : d.kind === "count" ? "count" : "days";
            const rowErr = validateRule(r);
            return (
              <div key={i} className="flex flex-wrap items-center gap-2">
                <select
                  aria-label="Condition"
                  className={SELECT_CLS}
                  value={r.field}
                  onChange={(e) => dispatch({ type: "field", i, field: e.target.value as SmartField })}
                >
                  {GROUPS.map((g) => (
                    <optgroup key={g} label={g}>
                      {FIELD_DEFS.filter((f) => f.group === g).map((f) => {
                        const h = holds[f.field];
                        return (
                          <option key={f.field} value={f.field} disabled={!!h} title={h?.reason} data-oi-reason={h?.code}>
                            {h ? h.reason : fieldLabel(f, platformName)}
                          </option>
                        );
                      })}
                    </optgroup>
                  ))}
                </select>
                <select aria-label="Operator" className={SELECT_CLS} value={r.op} onChange={(e) => dispatch({ type: "row", i, patch: { op: e.target.value as SmartOp } })}>
                  {opsFor(r.field).map((op) => <option key={op} value={op}>{OP_LABEL[op] ?? op}</option>)}
                </select>
                {d.kind === "enum" ? (
                  <select aria-label="Value" className={SELECT_CLS} value={r.value} onChange={(e) => dispatch({ type: "row", i, patch: { value: e.target.value } })}>
                    {ENUM_VALUES[r.field]!.map((v) => <option key={v} value={v}>{v}</option>)}
                  </select>
                ) : (
                  <IfInput
                    aria-label="Value"
                    className="w-24"
                    value={r.value}
                    onChange={(e) => dispatch({ type: "row", i, patch: { value: e.target.value } })}
                    placeholder={unit}
                  />
                )}
                {r.op === "between" && (
                  <>
                    <span className="text-[12px] text-fg-dim">and</span>
                    <IfInput aria-label="Upper value" className="w-24" value={r.value2}
                      onChange={(e) => dispatch({ type: "row", i, patch: { value2: e.target.value } })} placeholder={unit} />
                  </>
                )}
                {d.kind === "date" && (
                  <span className="text-[12px] text-fg-dim">
                    {r.op === "more_than" || r.op === "between" ? "days ago" : "days"}
                  </span>
                )}
                {r.field === "recent_spend" && (
                  <span className="flex items-center gap-1 text-[12px] text-fg-dim">
                    in last
                    <IfInput aria-label="Days" className="w-16" value={r.days} onChange={(e) => dispatch({ type: "row", i, patch: { days: e.target.value } })} />
                    days
                  </span>
                )}
                {d.timeframe && (
                  <select aria-label="Timeframe" className={SELECT_CLS} value={r.timeframe}
                    onChange={(e) => dispatch({ type: "row", i, patch: { timeframe: e.target.value as SmartTimeframe } })}>
                    {(Object.keys(TIMEFRAME_LABEL) as SmartTimeframe[]).map((t) => (
                      <option key={t} value={t}>{TIMEFRAME_LABEL[t]}</option>
                    ))}
                  </select>
                )}
                {d.scoped && (
                  <select aria-label="Scope" className={SELECT_CLS} value={r.scope}
                    onChange={(e) => dispatch({ type: "row", i, patch: { scope: e.target.value as SmartScope } })}>
                    <option value="creator">this creator</option>
                    <option value="org">whole agency</option>
                  </select>
                )}
                {rowErr && <span role="alert" className="text-[12px] text-err">{rowErr}</span>}
                {rows.length > 1 && (
                  <button type="button" className="grid h-6 w-6 place-items-center text-muted hover:text-err" onClick={() => dispatch({ type: "remove", i })} aria-label="Remove condition">
                    <X className="h-4 w-4" aria-hidden />
                  </button>
                )}
              </div>
            );
          })}
          <IfButton variant="link" icon={Plus} onClick={() => dispatch({ type: "add" })}>Add condition</IfButton>
        </div>

        <div className="flex flex-wrap items-center gap-3 border-t border-border pt-4">
          <span className="relative inline-flex">
            <IfButton onClick={() => void doPreview()} disabled={previewM.isPending || !valid} {...previewTap.props}
              className={cn(hold && "cursor-not-allowed opacity-50")}>
              {previewM.isPending ? "Counting…" : "Preview count"}
            </IfButton>
            <NotWiredNote open={previewTap.open} className="bottom-full left-0 mb-1">{hold?.reason}</NotWiredNote>
          </span>
          <ExtraTag />
          {st.preview && (
            <span className="text-[14px] text-fg">
              <b>{st.preview.count}</b>
              <span className="text-fg-dim"> / {st.preview.total_fans} fans match</span>
            </span>
          )}
        </div>
        {st.preview && st.preview.sample.length > 0 && (
          <div className="text-[12px] text-fg-dim">
            Sample: {st.preview.sample.slice(0, 8).map((s) => s.name).join(", ")}
            {st.preview.count > 8 && " …"}
          </div>
        )}
        {err && <div role="alert" data-oi-reason={st.errCode ?? undefined} className="text-[12px] text-err">{err}</div>}
      </div>
    </IfModal>
  );
}

export function SmartListsPage() {
  const creator = useGrowthCreator();
  const active = creator.accounts.find((a) => a.id === creator.accountId);
  const creatorName = active ? (active.nickname || active.name || active.id) : null;
  const platform = copyPlatformName(useAccountPlatform(creator.accountId));
  return (
    <GrowthRailFrame title={<span title={smartListsAbout(platform)}>Smart lists</span>} creator={creator}>
      <SmartListsTab accountId={creator.accountId} creatorName={creatorName} accountsLoading={creator.loading} />
    </GrowthRailFrame>
  );
}
