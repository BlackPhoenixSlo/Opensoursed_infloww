"use client";


import { Fragment, useCallback, useEffect, useMemo, useReducer, useRef, useState, type ReactNode } from "react";
import Link from "next/link";
import { ChevronRight, Layers, MoreHorizontal, Save, Send } from "lucide-react";

import NudgeOnlineTab from "@/components/settings/NudgeOnlineTab";
import { Menu } from "@/components/ui/Menu";
import {
  EmptyState, IF_TABLE, IfBody, IfButton, IfCard, IfCreatorSelect, IfEditorHeader, IfFilterFold, IfHelp, IfInput, IfModal, IfRangePicker,
  IfSelect, countActiveFilters, type IfOption,
} from "@/components/ui/infloww";
import { ifConfirm } from "@/components/ui/ifConfirm";
import { EditorSaveContext, EditorSlotsContext, type EditorSaveReg } from "@/components/ui/ifModal";
import { ExtraTag } from "@/components/ui/primitives";
import { useAccountConfig } from "@/hooks/useAccountConfig";
import { useAutomationRules, useSwitchKind, type AutomationRule } from "@/hooks/useAutomations";
import { nudgeDraftKey } from "@/hooks/useNudgeConfig";
import { clearDraft } from "@/lib/pendingDraft";
import { type LifecycleKind } from "@/hooks/useLifecycleMessageConfig";
import { useNudgeConfig } from "@/hooks/useNudgeConfig";
import { useFreePageRefusal } from "@/hooks/usePaidPage";
import { useReportTimeZone } from "@/lib/appliedSettings";
import { EXTRA_LABEL } from "@/lib/openinflowwwwExtras";
import { cn } from "@/lib/utils";

import { AutomatedCard, ScratchLink } from "./CreateMessagePopUp";
import { NewMessageTypeSelect, type NewMessageNav } from "./NewMessageHeader";
import { AUTOMATED_MESSAGE_TYPES, type AutomatedMessageType, type NewMessageType } from "./newMessageView";
import { rowUiInit, rowUiReducer } from "./automatedTabState";
import { type ColumnLabel, dayOf, extrasCells, payloadLines, shortDate, slotLines, statusOf, welcomeLines } from "./automatedRows";
import {
  automatedEditorReducer, formatSavedAt, initAutomatedEditor, isDirty, showSaved, type EditorPlace, type EditorRun, type EditorTarget,
} from "./automatedEditorState";
import { DelayedWelcomeEditor } from "./DelayedWelcomeEditor";
import LifecycleMessageEditor, { PAID_ONLY_KINDS } from "./LifecycleMessageEditor";
import PurchaseFollowupEditor from "./PurchaseFollowupEditor";
import { SM, SM_AUTOMATED_COLUMNS, SM_TRIGGERS } from "./smartMessagesControls";
import { StatusPill } from "@/components/automations/StatusPill";
import { SkeletonRows } from "@/components/ui/Skeleton";
import { useAccounts, useActiveAccounts } from "@/hooks/useAccounts";

export type WiredTrigger = AutomatedMessageType;
const NUDGE: WiredTrigger = "Nudge";
const WELCOME: WiredTrigger = "Delayed welcome";
const PURCHASED: WiredTrigger = "Purchased";
const LIFECYCLE = [
  ["Nearing expiry", "expiry_message"],
  ["Expired", "expired_message"],
  ["Resubscribe", "resubscribe_message"],
  ["Birthday", "birthday_message"],
] as const satisfies readonly (readonly [WiredTrigger, LifecycleKind])[];
const LIFECYCLE_KIND = new Map<string, LifecycleKind>(LIFECYCLE);
const WIRED_TRIGGERS: ReadonlySet<string> = new Set<string>(AUTOMATED_MESSAGE_TYPES);
const STATUS_VALUES = [SM.statusScheduled, SM.statusActive, SM.statusCompleted, SM.statusCanceled];

type Row = {
  trigger: WiredTrigger;
  kind: string;
  on: boolean;
  created: string | null;
  search: string[];
  preview: string[];
  cells: Partial<Record<ColumnLabel, ReactNode>>;
  status: string;
};
type Filters = { q: string; status: string; trigger: string; createdFrom: string; createdTo: string };
const NO_FILTERS: Filters = { q: "", status: "", trigger: "", createdFrom: "", createdTo: "" };
const FOLDED = ["status", "trigger", ["createdFrom", "createdTo"]] as const;

const sentOf = (r: AutomationRule) => (typeof r.sent === "number" ? r.sent.toLocaleString("en-US") : undefined);

export default function AutomatedMessagesTab({ accountId }: { accountId: string | null }) {
  const rulesQ = useAutomationRules(accountId);
  const accountsLoading = useAccounts().isLoading;
  const loading = rulesQ.isLoading || (!accountId && accountsLoading);
  const cfgQ = useNudgeConfig(accountId);
  const reportTz = useReportTimeZone(accountId);
  const [draft, setDraft] = useState<Filters>(NO_FILTERS);
  const [applied, setApplied] = useState<Filters>(NO_FILTERS);
  const [editing, setEditing] = useState<WiredTrigger | null>(null);
  const [ui, dispatchUi] = useReducer(rowUiReducer<Row>, accountId, rowUiInit<Row>);
  if (ui.accountId !== accountId) dispatchUi({ type: "creator", accountId });
  const { cancelling, expanded } = ui;
  const switchKind = useSwitchKind(accountId);

  const toggleExpand = useCallback((trigger: WiredTrigger) => dispatchUi({ type: "toggle", trigger }), []);

  const rows = useMemo<Row[]>(() => {
    const out: Row[] = [];
    if (!accountId) return out;
    const messages = (trigger: WiredTrigger, status: string, preview: string[], text = preview[0]) => {
      const count = preview.length;
      const isExpanded = expanded.has(trigger);
      return (
        <div className="flex items-start gap-2 max-md:max-w-[calc(100cqw-132px)]">
          <button
            type="button"
            aria-expanded={isExpanded}
            aria-label={`${isExpanded ? "Collapse" : "Expand"} ${trigger}`}
            onClick={(e) => { e.stopPropagation(); toggleExpand(trigger); }}
            className="mt-0.5 grid h-5 w-5 shrink-0 place-items-center rounded text-fg-dim hover:bg-bg-elev-2 hover:text-fg"
          >
            <ChevronRight className={cn("h-4 w-4 transition-transform", isExpanded && "rotate-90")} aria-hidden />
          </button>
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-2">
              <button
                type="button"
                data-sm-message=""
                className="min-w-0 flex-1 break-words text-left hover:text-accent md:truncate max-md:line-clamp-2"
                onClick={() => setEditing(trigger)}
              >
                {text}
              </button>
              <span
                data-sm-count=""
                title={`${count} ${count === 1 ? "message" : "messages"}`}
                aria-label={`${count} ${count === 1 ? "message" : "messages"}`}
                className="inline-flex shrink-0 items-center gap-1 rounded bg-bg-elev-2 px-1.5 py-0.5 text-[11px] font-medium text-fg-dim tabular-nums"
              >
                <Layers className="h-3 w-3 shrink-0" aria-hidden />
                {count}
              </span>
            </div>
            <span className="block truncate text-[12px] text-fg-dim md:hidden">{trigger} · {status}</span>
          </div>
        </div>
      );
    };
    // rulesQ keeps the previous Creator's list while the next loads: match account_id.
    const rule = (rulesQ.data ?? []).find((r) => r.kind === "nudge_online" && r.account_id === accountId);
    if (rule) {
      const cfg = cfgQ.data?.account_id === accountId ? cfgQ.data : undefined;
      const merged = { ...cfg?.defaults, ...cfg?.config };
      const lines = merged.nudge_line_text === false ? [] : slotLines(merged.slots);
      const preview = lines.length > 0 ? lines : [rule.name];
      const status = statusOf(rule.is_enabled);
      out.push({
        trigger: NUDGE,
        kind: rule.kind,
        on: rule.is_enabled,
        created: dayOf(rule.created_at, reportTz),
        search: [rule.name, ...lines],
        preview,
        status,
        cells: {
          Messages: messages(NUDGE, status, preview),
          Status: <SmPill status={status} />,
          Trigger: NUDGE,
          "Date created": shortDate(rule.created_at, reportTz) ?? undefined,
        },
      });
    }
    const welcome = (rulesQ.data ?? []).find((r) => r.kind === "send_welcome" && r.account_id === accountId);
    if (welcome) {
      const stored = welcome.payload?.message;
      const saved = Array.isArray(stored) ? stored[0] : stored;
      const question = typeof welcome.payload?.question === "string" ? welcome.payload.question : "";
      const preview = welcomeLines(stored, question.trim() || welcome.name, welcome.payload?.follow_ups);
      const text = typeof saved === "string" && saved.trim() ? saved.trim() : welcome.name;
      const status = statusOf(welcome.is_enabled, welcome.payload);
      out.push({
        trigger: WELCOME,
        kind: welcome.kind,
        on: welcome.is_enabled,
        created: dayOf(welcome.created_at, reportTz),
        search: [welcome.name, ...preview],
        preview,
        status,
        cells: {
          Messages: messages(WELCOME, status, preview, text),
          Status: <SmPill status={status} />,
          Trigger: WELCOME,
          Sent: sentOf(welcome),
          ...extrasCells(typeof saved === "string" && saved.trim() ? welcome.payload : { ...welcome.payload, media_ids: [] }, reportTz),
          "Date created": shortDate(welcome.created_at, reportTz) ?? undefined,
        },
      });
    }
    const textRules: (readonly [WiredTrigger, string])[] = [[PURCHASED, "purchase_followup"], ...LIFECYCLE];
    for (const [trigger, kind] of textRules) {
      const r = (rulesQ.data ?? []).find((x) => x.kind === kind && x.account_id === accountId);
      if (!r) continue;
      const preview = payloadLines(r.payload, r.name);
      const status = statusOf(r.is_enabled, r.payload);
      out.push({
        trigger,
        kind,
        on: r.is_enabled,
        created: dayOf(r.created_at, reportTz),
        search: [r.name, ...preview],
        preview,
        status,
        cells: {
          Messages: messages(trigger, status, preview),
          Status: <SmPill status={status} />,
          Trigger: trigger,
          Sent: sentOf(r),
          ...extrasCells(r.payload, reportTz),
          "Date created": shortDate(r.created_at, reportTz) ?? undefined,
        },
      });
    }
    return out;
  }, [rulesQ.data, cfgQ.data, accountId, reportTz, expanded, toggleExpand]);

  const q = applied.q.trim().toLowerCase();
  const shown = rows.filter((r) =>
    (!q || r.search.some((s) => s.toLowerCase().includes(q)))
    && (!applied.status || r.status === applied.status)
    && (!applied.trigger || r.trigger === applied.trigger)
    && (!applied.createdFrom || (!!r.created && r.created >= applied.createdFrom))
    && (!applied.createdTo || (!!r.created && r.created <= applied.createdTo)));

  const failures = [
    rulesQ.isError && rulesQ.data === undefined && "Couldn't load this Creator's automations.",
  ].filter((f): f is string => !!f);

  const set = (patch: Partial<Filters>) => setDraft((d) => ({ ...d, ...patch }));
  const tableWidth = SM_AUTOMATED_COLUMNS.reduce((w, c) => w + c.width, 0);

  return (
    <IfBody className="pb-6">
      <form
        className="flex flex-wrap items-center"
        onSubmit={(e) => { e.preventDefault(); setApplied(draft); }}
      >
        <IfInput
          search
          aria-label={SM.autoSearch.label}
          placeholder={SM.autoSearch.label}
          value={draft.q}
          onChange={(e) => set({ q: e.target.value })}
          onClear={() => set({ q: "" })}
          className="mb-4 mr-4 w-full sm:w-[320px]"
        />
        <IfFilterFold active={countActiveFilters(applied, NO_FILTERS, FOLDED)} className="mb-4 mr-2">
          <Field id="sm-auto-status" label={SM.autoStatus.label}>
            <FilterSelect id="sm-auto-status" value={draft.status} onChange={(status) => set({ status })}
              options={STATUS_VALUES.map((s) => ({ value: s.label, label: s.label }))} />
          </Field>
          <Field id="sm-auto-trigger" label={SM.autoTrigger.label}>
            <FilterSelect id="sm-auto-trigger" value={draft.trigger} onChange={(trigger) => set({ trigger })}
              options={SM_TRIGGERS.filter((t) => WIRED_TRIGGERS.has(t.label)).map((t) => ({ value: t.label, label: t.label }))} />
          </Field>
          <Field id="sm-auto-date-created" label={SM.autoDateCreated.label} labelWidth={90}>
            <IfRangePicker
              id="sm-auto-date-created"
              from={draft.createdFrom}
              to={draft.createdTo}
              onChange={({ from, to }) => set({ createdFrom: from, createdTo: to })}
              className="max-w-full"
            />
          </Field>
        </IfFilterFold>
        <div className="mb-4 flex gap-2">
          <IfButton onClick={() => { setDraft(NO_FILTERS); setApplied(NO_FILTERS); }}>{SM.autoReset.label}</IfButton>
          <IfButton type="submit" variant="primary">{SM.autoSearchButton.label}</IfButton>
        </div>
      </form>

      <div className="@container overflow-x-auto">
        <table className={cn(IF_TABLE.table, "table-fixed")} style={{ width: tableWidth }}>
          <thead>
            <tr>
              {SM_AUTOMATED_COLUMNS.map((c) => (
                <th key={c.id} style={{ width: c.width }}
                  className={cn(
                    IF_TABLE.th,
                    IF_TABLE.thDivider,
                    "border-b border-border",
                    c.id === MESSAGES && "md:sticky md:left-0 md:z-[1] md:shadow-[6px_0_6px_-4px_rgba(0,0,0,.35)] md:[html[data-theme=light]_&]:shadow-[6px_0_6px_-4px_#f5f6fa]",
                    c.id === ACTIONS && cn(IF_TABLE.fixedRightHead, "z-[1] text-center"),
                  )}>
                  {c.label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {loading ? (
              <SkeletonRows cols={SM_AUTOMATED_COLUMNS.length} rows={5} cellClassName={IF_TABLE.td} />
            ) : (
              <>
                {shown.map((r) => (
                  <Fragment key={r.trigger}>
                    <tr onClick={() => setEditing(r.trigger)} className={cn(IF_TABLE.row, "group cursor-pointer hover:bg-bg-elev-1")}>
                      {SM_AUTOMATED_COLUMNS.map((c) => {
                        const v = c.id === ACTIONS
                          ? <RowActions row={r} pending={switchKind.isPending} onCancel={() => dispatchUi({ type: "askCancel", row: r })} />
                          : r.cells[c.label];
                        const fixed = c.id === ACTIONS
                          ? cn(IF_TABLE.fixedRight, "z-[1] text-center group-hover:bg-bg-elev-1 has-[[aria-expanded=true]]:z-20")
                          : c.id === MESSAGES
                            ? "md:sticky md:left-0 md:z-[1] bg-bg group-hover:bg-bg-elev-1 md:shadow-[6px_0_6px_-4px_rgba(0,0,0,.35)] md:[html[data-theme=light]_&]:shadow-[6px_0_6px_-4px_#f5f6fa]"
                            : false;
                        return v === undefined
                          ? <td key={c.id} className={cn(IF_TABLE.td, "text-muted", fixed)}>—</td>
                          : <td key={c.id} className={cn(IF_TABLE.td, fixed)}>{v}</td>;
                      })}
                    </tr>
                    {expanded.has(r.trigger) && (
                      <tr data-sm-expanded={r.trigger} className="border-b border-border bg-bg-elev-1/60">
                        <td colSpan={SM_AUTOMATED_COLUMNS.length} className="p-0">
                          <div className="sticky left-0 w-[100cqw] px-11 py-3">
                            <ul className="space-y-1.5 text-[13px] text-fg">
                              {r.preview.map((line, i) => (
                                <li key={i} className="whitespace-pre-wrap break-words">
                                  {r.preview.length > 1 && <span className="mr-2 text-fg-dim tabular-nums">{i + 1}.</span>}
                                  {line}
                                </li>
                              ))}
                            </ul>
                          </div>
                        </td>
                      </tr>
                    )}
                  </Fragment>
                ))}
                {failures.map((f) => <EmptyRow key={f} extra>{f}</EmptyRow>)}
                {shown.length === 0 && failures.length === 0 && <EmptyRow>{SM.autoEmpty.label}</EmptyRow>}
              </>
            )}
          </tbody>
        </table>
      </div>

      {switchKind.isError && <p className="mt-2 text-sm text-err">Couldn&apos;t cancel: {switchKind.error.message}</p>}
      {cancelling && (
        <IfModal
          width={416}
          title="Cancel message"
          onClose={() => dispatchUi({ type: "closeCancel" })}
          footer={(
            <>
              <IfButton onClick={() => dispatchUi({ type: "closeCancel" })}>Not now</IfButton>
              <IfButton
                variant="primary"
                disabled={switchKind.isPending}
                onClick={() => switchKind.mutate(
                  { kind: cancelling.kind, enable: false }, { onSettled: () => dispatchUi({ type: "closeCancel" }) })}
              >
                Proceed with cancellation
              </IfButton>
            </>
          )}
        >
          <p className="text-fg-dim">The selected smart message will no longer be sent.</p>
          <p className="mt-2 text-sm"><span className="font-medium">{cancelling.trigger}</span> · <span className="text-fg-dim">{cancelling.preview[0]}</span></p>
        </IfModal>
      )}
      {editing && <AutomatedEditor trigger={editing} accountId={accountId} onClose={() => setEditing(null)} />}
    </IfBody>
  );
}

function RowActions({ row, pending, onCancel }: { row: Row; pending: boolean; onCancel: () => void }) {
  if (!row.on) return <span className="text-muted">—</span>;
  return (
    <span className="inline-flex justify-center" onClick={(e) => e.stopPropagation()}>
      <Menu
        align="right"
        position="fixed"
        menuLabel={`Actions for ${row.trigger}`}
        trigger={(p) => (
          <button
            type="button"
            aria-label={`Actions for ${row.trigger}`}
            {...p}
            className="grid h-7 w-7 place-items-center rounded text-fg-dim hover:bg-bg-elev-2 hover:text-fg disabled:opacity-50"
          >
            <MoreHorizontal className="h-4 w-4" aria-hidden />
          </button>
        )}
        items={[
          { label: "Cancel", onClick: onCancel, disabled: pending, danger: true },
        ]}
      />
    </span>
  );
}

function SmPill({ status }: { status: string }) {
  const tone = status === SM.statusActive.label ? "active" : status === SM.statusCanceled.label ? "warn" : "idle";
  return <StatusPill status={{ label: status, tone }} className="leading-4" />;
}

export const TRIGGER_TEXT = {
  Nudge: "Fan comes online",
  "Delayed welcome": "Fan subscribes for the first time",
  Purchased: "Fan purchases PPV",
  "Nearing expiry": "Fan's subscription near expiry",
  Expired: "Fan's subscription expired",
  Resubscribe: "Fan resubscribes after a break",
  Birthday: "Fan's birthday",
} as const satisfies Record<WiredTrigger, string>;
const TRIGGER_OPTIONS: IfOption[] = Object.entries(TRIGGER_TEXT).map(([value, label]) => ({ value, label }));
export const RANDOM_PICK_HINT = "If several messages share the same condition, the system will randomly select one to execute.";

export function AutomatedEditor({
  trigger: opened, accountId: openedAccount, onClose, nav,
}: {
  trigger: WiredTrigger;
  accountId: string | null;
  onClose: () => void;
  nav?: NewMessageNav;
}) {
  const accounts = useActiveAccounts();
  const [state, dispatch] = useReducer(automatedEditorReducer, undefined, () => initAutomatedEditor(opened, openedAccount));
  const [reg, setReg] = useState<EditorSaveReg | null>(null);
  const [actionSlot, setActionSlot] = useState<HTMLElement | null>(null);
  const [schedulingSlot, setSchedulingSlot] = useState<HTMLElement | null>(null);
  const [unsendSlot, setUnsendSlot] = useState<HTMLElement | null>(null);
  const [extrasSlot, setExtrasSlot] = useState<HTMLElement | null>(null);
  const slots = useMemo(() => ({ action: actionSlot, scheduling: schedulingSlot, unsend: unsendSlot, extras: extrasSlot }),
    [actionSlot, schedulingSlot, unsendSlot, extrasSlot]);
  const { trigger } = state;
  const accountId = state.accountId ?? accounts[0]?.id ?? null;
  const reportTz = useReportTimeZone(accountId);
  const onNavAccount = nav?.onAccount;
  useEffect(() => {
    onNavAccount?.(accountId);
  }, [accountId, onNavAccount]);
  const dirty = isDirty(state);
  const saving = state.savingAt !== null || !!reg?.pending;
  const onTouched = useCallback(() => dispatch({ type: "touch" }), []);
  const move = (to: EditorTarget) => dispatch({ type: "switch", to });
  const asking = state.pendingSwitch;
  const askedFor = useRef<EditorTarget | null>(null);
  useEffect(() => {
    if (!asking || askedFor.current === asking) return;
    askedFor.current = asking;
    void ifConfirm("Discard your unsaved changes?", { confirmLabel: "Discard", danger: true })
      .then((ok) => dispatch({ type: ok ? "confirm" : "cancel" }));
  }, [asking]);
  const { discarded, closed, leavingTo } = state;
  const fallbackAccount = accounts[0]?.id ?? null;
  const cleared = useRef<EditorPlace | null>(null);
  useEffect(() => {
    if (!discarded || cleared.current === discarded) return;
    cleared.current = discarded;
    const id = discarded.accountId ?? fallbackAccount;
    if (discarded.trigger === NUDGE && id) clearDraft(nudgeDraftKey(id));
  }, [discarded, fallbackAccount]);
  useEffect(() => {
    if (closed) (nav?.onBack ?? onClose)();
  }, [closed, nav, onClose]);
  useEffect(() => {
    if (!leavingTo) return;
    nav?.onType(leavingTo.to, leavingTo.accountId);
  }, [leavingTo, nav]);
  const leaveViaNav = (to: NewMessageType, id: string | null) => {
    if (!nav) return;
    if (dirty && trigger === NUDGE && id) {
      dispatch({ type: "navAway", to: { to, accountId: id } });
      return;
    }
    nav.onType(to, id);
  };
  const editorNav: NewMessageNav | undefined = nav && {
    ...nav,
    onType: (to, id) => leaveViaNav(to, id),
  };
  async function switchTriggerViaNav(to: WiredTrigger) {
    if (!nav || to === trigger) return;
    if (dirty && !await ifConfirm("Discard your unsaved changes?", { confirmLabel: "Discard", danger: true })) return;
    leaveViaNav(to, accountId);
  }
  const requestClose = () => dispatch({ type: "close" });
  const inFlight = useRef(false);
  const run = async (what: EditorRun) => {
    if (!reg || saving || inFlight.current) return;
    inFlight.current = true;
    dispatch({ type: "saveStart", run: what });
    const ok = await reg[what]();
    inFlight.current = false;
    dispatch(ok ? { type: "saved", at: Date.now() } : { type: "saveFailed" });
  };
  const on = !!reg?.on;
  const busyWith = (what: EditorRun) => saving && state.running === what;
  const key = `${trigger}|${accountId ?? ""}`;
  if (closed || leavingTo) return null;
  return (
    <IfModal label="New message" width={722} size="editor" onClose={requestClose} keyboard={!dirty} closable={false} footerSlot>
      <EditorSaveContext.Provider value={setReg}>
        <EditorSlotsContext.Provider value={slots}>
          <div className="sticky -top-6 z-10 -mx-6 -mt-6 mb-4">
            <IfEditorHeader title="New message" onBack={requestClose} error={reg?.error}
              status={(
                <span className="flex items-center gap-2">
                  {editorNav && (
                    <NewMessageTypeSelect
                      type={trigger}
                      nav={editorNav}
                      accountId={accountId}
                      touched={dirty}
                      busy={saving}
                    />
                  )}
                  {on && <StatusPill status={{ label: "Active", tone: "active" }} className="leading-4" />}
                  {showSaved(state) && state.savedTime !== null && !saving && (
                    <span className="text-[12px] text-ok">Saved at: {formatSavedAt(state.savedTime, reportTz)}</span>
                  )}
                </span>
              )}
              extra={on && (
                <IfButton onClick={() => void run("turnOff")} disabled={saving}>
                  {busyWith("turnOff") ? "Turning off…" : "Turn off"}
                </IfButton>
              )}
              save={{
                label: "Save", icon: Save, onClick: () => void run("save"), disabled: !reg?.canSave || saving,
                disabledReason: on ? reg?.refusal ?? undefined : undefined,
                pending: busyWith("save"), pendingLabel: "Saving…",
              }}
              publish={on ? undefined : {
                label: "Publish", icon: Send, onClick: () => void run("publish"), disabled: !reg?.canPublish || saving,
                disabledReason: reg?.refusal ?? undefined, pending: busyWith("publish"), pendingLabel: "Publishing…",
              }} />
          </div>
          <div className="space-y-4">
            <IfCard title="Send to" collapsible>
              <div className="mt-4">
                <IfCreatorSelect accounts={accounts} value={accountId} onChange={(id) => id !== accountId && move({ accountId: id })}
                  disabled={saving} className="w-full sm:w-[320px]" />
              </div>
            </IfCard>
            <IfCard title="Rules" collapsible>
              <div className="mt-4 space-y-2">
                <label htmlFor="ae-trigger" className="block text-[14px] font-medium text-fg">Trigger</label>
                <IfSelect id="ae-trigger" aria-label="Trigger" value={trigger} options={TRIGGER_OPTIONS}
                  onChange={(v) => {
                    const to = v as WiredTrigger;
                    if (nav) void switchTriggerViaNav(to);
                    else move({ trigger: to });
                  }} disabled={saving} className="w-full sm:w-[320px]" />
                <p className="text-[14px] text-fg-dim">{RANDOM_PICK_HINT}</p>
                <div ref={setActionSlot} className="pt-2 empty:hidden" />
              </div>
            </IfCard>
            <div ref={setSchedulingSlot} className="empty:hidden" />
            <IfCard title="Message" extra={(
              <span className="flex items-center gap-3"><span ref={setUnsendSlot} className="contents" /><ExtraTag /></span>
            )}>
              <div className="mt-4">
                {trigger === NUDGE
                  ? <NudgeOnlineTab key={key} initialAccountId={accountId} fixedAccount onTouched={onTouched} />
                  : trigger === PURCHASED
                    ? <PurchaseFollowupEditor key={key} accountId={accountId} onTouched={onTouched} />
                    : LIFECYCLE_KIND.has(trigger)
                      ? <LifecycleMessageEditor key={key} accountId={accountId} kind={LIFECYCLE_KIND.get(trigger)!}
                          onTouched={onTouched} />
                      : <DelayedWelcomeEditor key={key} accountId={accountId} onTouched={onTouched} />}
              </div>
            </IfCard>
            {trigger !== NUDGE && <CotagRow accountId={accountId} />}
            <div ref={setExtrasSlot} className="space-y-4 empty:hidden" />
          </div>
        </EditorSlotsContext.Provider>
      </EditorSaveContext.Provider>
    </IfModal>
  );
}

function CotagRow({ accountId }: { accountId: string | null }) {
  const q = useAccountConfig(accountId);
  const handle = q.data?.config?.cotag_username;
  const shown = q.isError ? "Couldn't load" : !q.data?.config ? "…" : handle ? `@${handle}` : "Off";
  return (
    <IfCard title="Tag other Creator(s)">
      <div className="mt-4 flex flex-wrap items-center gap-x-3 gap-y-1 text-[14px]">
        <span className="text-fg-dim">Auto co-tag</span>
        <span className="text-fg">{shown}</span>
        <Link href="/settings/cotag" target="_blank" rel="noreferrer" className="text-accent hover:text-accent-hover">
          Change in Settings
        </Link>
      </div>
      <IfHelp>Set per Creator: this message tags that co-creator when its media isn&apos;t solo.</IfHelp>
    </IfCard>
  );
}

export function AutomatedMessageCards({ accountId = null }: {
  accountId?: string | null;
}) {
  const freeRefusal = useFreePageRefusal(accountId);
  const refusalOf = (label: string) => {
    const kind = LIFECYCLE_KIND.get(label);
    return kind && PAID_ONLY_KINDS.has(kind) ? freeRefusal : null;
  };
  return (
    <>
      <p className="sm:col-span-2 text-sm text-fg-dim">
        <ScratchLink mode={NUDGE}>{SM.popUpScratch.label}</ScratchLink>
        {" "}{SM.popUpTemplates.label}
      </p>
      {SM_TRIGGERS.map((t) => t.card && (
        <AutomatedCard
          key={t.id}
          title={t.card.label}
          desc={t.card.desc}
          tag={"tag" in t.card ? t.card.tag : undefined}
          trigger={WIRED_TRIGGERS.has(t.label) ? (t.label as WiredTrigger) : undefined}
          refusal={refusalOf(t.label)}
        />
      ))}
    </>
  );
}


function FilterSelect({ id, value = "", options = [], onChange }: {
  id: string;
  value?: string;
  options?: IfOption[];
  onChange?: (value: string) => void;
}) {
  return (
    <span className="inline-flex w-full sm:w-[212px]">
      <IfSelect
        id={id}
        value={value || null}
        placeholder="All"
        options={[{ value: "", label: "All" }, ...options]}
        onChange={(v) => onChange?.(v)}
        className="w-full"
      />
    </span>
  );
}

const MESSAGES = "growth-smart-messages#39";
const ACTIONS = "growth-smart-messages#52";

function Field({ id, label, labelWidth = 70, children }: { id: string; label: string; labelWidth?: number; children: ReactNode }) {
  return (
    <div className="mb-4 mr-10 flex max-w-full items-center max-sm:mr-0 max-sm:w-full">
      <label htmlFor={id} style={{ minWidth: labelWidth }} className="mr-1 shrink-0 whitespace-nowrap text-[14px] text-fg">{label}</label>
      {children}
    </div>
  );
}

function EmptyRow({ children, extra = false }: { children: ReactNode; extra?: boolean }) {
  return (
    <tr>
      <td colSpan={SM_AUTOMATED_COLUMNS.length} className="p-0">
        <div className="sticky left-0 w-[100cqw]">
          {extra
            ? <p title={EXTRA_LABEL} className="py-10 text-center text-[14px] text-muted">{children}</p>
            : <EmptyState kind="data" text={children} className="min-h-[400px]" />}
        </div>
      </td>
    </tr>
  );
}
