"use client";

import { Fragment, useEffect, useReducer, useRef, type ReactNode } from "react";
import { Check, Minus, Plus } from "lucide-react";

import { IF_BTN_PRIMARY, RADIO, SettingsPanel, TABLE_ROW } from "@/components/settings/SettingsPanel";
import { IfTabs } from "@/components/ui/infloww";
import { pageCards } from "@/lib/dashboardCards";
import { EXTRA_LABEL } from "@/lib/openinflowwwwExtras";
import { pageActions } from "@/lib/permissionActions";
import { cn } from "@/lib/utils";
import {
  actionOf,
  buildRolePayload,
  commonScope,
  initPermissionEditorState,
  optInNote,
  PAGE_HREFS,
  permissionEditorReducer,
  permissionTabs,
  PLATFORM_TABS,
  SCOPES,
  tabFunctionKeys,
  tabGroupKeys,
  tabPageHrefs,
  triState,
  type PageItem,
  type PermissionRole,
  type Scope,
  type TriCheckState,
} from "@/components/settings/permissionEditorState";

export { optInNote, PAGE_HREFS, permissionTabs, PLATFORM_TABS, type PermissionRole, type Scope };

const TAB_MODELS = permissionTabs();

const CELL = "px-[var(--if-row-px)] py-3 align-middle";
const HEAD_CELL = "h-[46px] px-[var(--if-row-px)] font-normal whitespace-nowrap";
const SEP = "h-3.5 w-px shrink-0 bg-[var(--if-line)]";
const EXPAND_BTN =
  "grid size-[18px] shrink-0 place-items-center rounded-[3px] border border-[var(--if-line)] bg-[var(--if-bg)] text-[var(--if-fg-2)] hover:border-[var(--if-accent)] hover:text-[var(--if-accent)] cursor-pointer";

function TriCheckbox({
  state,
  disabled,
  value,
  "aria-label": ariaLabel,
  onChange,
}: {
  state: TriCheckState;
  disabled?: boolean;
  value?: string;
  "aria-label": string;
  onChange: (checked: boolean) => void;
}) {
  const ref = useRef<HTMLInputElement>(null);
  const checked = state === "checked";
  const mixed = state === "indeterminate";

  useEffect(() => {
    if (ref.current) ref.current.indeterminate = mixed;
  }, [mixed]);

  return (
    <span className="relative inline-flex size-4 shrink-0 items-center justify-center">
      <input
        ref={ref}
        type="checkbox"
        value={value}
        aria-label={ariaLabel}
        aria-checked={mixed ? "mixed" : checked}
        checked={checked}
        disabled={disabled}
        onChange={(e) => onChange(e.target.checked)}
        className={cn(
          "peer appearance-none size-4 rounded-[3px] border bg-[var(--if-bg)] cursor-pointer",
          mixed ? "border-[var(--if-accent)]" : "border-[var(--if-line)]",
          "checked:border-[var(--if-accent)] checked:bg-[var(--if-accent)]",
          "focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-[var(--if-accent)]",
          "disabled:cursor-not-allowed disabled:opacity-45 disabled:checked:border-[var(--if-fg-3)] disabled:checked:bg-[var(--if-fg-3)]",
        )}
      />
      {checked && <Check size={11} strokeWidth={3} aria-hidden className="pointer-events-none absolute text-white" />}
      {mixed && <span aria-hidden className="pointer-events-none absolute size-2 rounded-[1px] bg-[var(--if-accent)]" />}
    </span>
  );
}

export default function PermissionEditor({
  role,
  onSave,
  onBack,
  canSave,
  children,
}: {
  role: PermissionRole;
  onSave: (role: PermissionRole) => void;
  onBack: () => void;
  canSave: boolean;
  children?: ReactNode;
}) {
  const [state, dispatch] = useReducer(permissionEditorReducer, role, (r) => initPermissionEditorState(r, TAB_MODELS));
  const activeModel = TAB_MODELS.find((t) => t.tab === state.tab)!;
  const activeHrefs = tabPageHrefs(activeModel);
  const activeGroupKeys = tabGroupKeys(activeModel);
  const activeFuncs = tabFunctionKeys(activeModel);

  const allMenusState = triState(activeHrefs.map((h) => state.allowed[h]));
  const funcValues = [
    ...activeFuncs.actionNames.map((a) => state.actions[a]),
    ...activeFuncs.cardKeys.map((k) => state.cards[k]),
  ];
  const hasFunctions = funcValues.length > 0;
  const allFunctionsState = triState(funcValues);
  const allScope = commonScope(state.scopes, activeHrefs);
  const allExpanded = activeGroupKeys.length > 0 && activeGroupKeys.every((k) => state.expanded[k]);

  const renderPageRow = (page: PageItem, child: boolean) => {
    const checked = state.allowed[page.href];
    const actions = pageActions(page.href);
    const cards = pageCards(page.href);
    const pageScope = state.scopes[page.href];

    return (
      <tr key={page.href} className={TABLE_ROW}>
        <td className={CELL}>
          <label className="inline-flex items-center gap-3 cursor-pointer">
            <TriCheckbox
              state={checked ? "checked" : "unchecked"}
              value={page.href}
              aria-label={page.label}
              onChange={(next) => dispatch({ type: "togglePage", href: page.href, checked: next })}
            />
            <span aria-hidden className={SEP} />
            <span className={cn(child ? "pl-5" : "pl-2", "text-[var(--if-fg)]")}>{page.label}</span>
          </label>
        </td>
        <td className={CELL}>
          <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
            <label className="inline-flex items-center gap-1.5 text-[var(--if-fg-3)] cursor-not-allowed whitespace-nowrap">
              <TriCheckbox state="checked" disabled aria-label={`${page.label}: View list`} onChange={() => {}} />
              <span>View list</span>
            </label>
            {actions.map(([key, label]) => {
              const name = actionOf(key);
              return (
                <label
                  key={key}
                  className={cn(
                    "inline-flex items-center gap-1.5 whitespace-nowrap",
                    checked ? "cursor-pointer text-[var(--if-fg)]" : "cursor-not-allowed text-[var(--if-fg-3)]",
                  )}
                >
                  <TriCheckbox
                    state={state.actions[name] ? "checked" : "unchecked"}
                    value={key}
                    disabled={!checked}
                    aria-label={`${page.label}: ${label}`}
                    onChange={(next) => dispatch({ type: "toggleAction", action: name, checked: next })}
                  />
                  <span>{label}</span>
                </label>
              );
            })}
            {cards.map(([key, label]) => (
              <label
                key={key}
                className={cn(
                  "inline-flex items-center gap-1.5 whitespace-nowrap",
                  checked ? "cursor-pointer text-[var(--if-fg)]" : "cursor-not-allowed text-[var(--if-fg-3)]",
                )}
              >
                <TriCheckbox
                  state={state.cards[key] ? "checked" : "unchecked"}
                  value={key}
                  disabled={!checked}
                  aria-label={`${page.label}: ${label} card`}
                  onChange={(next) => dispatch({ type: "toggleCard", key, checked: next })}
                />
                <span>{`${label} card`}</span>
              </label>
            ))}
          </div>
        </td>
        <td className={CELL}>
          <div
            role="radiogroup"
            aria-label={`${page.label} data permissions`}
            className="flex flex-wrap items-center gap-x-4 gap-y-1.5"
          >
            {SCOPES.map((s) => (
              <label
                key={s.value}
                className={cn(
                  "inline-flex items-center gap-1.5 whitespace-nowrap",
                  checked ? "cursor-pointer text-[var(--if-fg)]" : "cursor-not-allowed text-[var(--if-fg-3)]",
                )}
              >
                <input
                  type="radio"
                  name={`scope-${page.href}`}
                  value={s.value}
                  checked={pageScope === s.value}
                  disabled={!checked}
                  onChange={() => dispatch({ type: "setPageScope", href: page.href, scope: s.value })}
                  className={cn(RADIO, "disabled:opacity-45 disabled:cursor-not-allowed")}
                />
                <span>{s.label}</span>
              </label>
            ))}
          </div>
        </td>
      </tr>
    );
  };

  return (
    <SettingsPanel
      title={`Set permissions for ${role.name}`}
      onBack={onBack}
      actions={
        <button
          type="button"
          className={IF_BTN_PRIMARY}
          disabled={!canSave}
          onClick={() => onSave(buildRolePayload(role, state))}
        >
          Save
        </button>
      }
    >
      <div className="text-[length:var(--if-fs)] text-[var(--if-fg)]">
        {children}
        <IfTabs
          aria-label="Permission platforms"
          tabs={PLATFORM_TABS.map((t) => ({ value: t, label: t }))}
          value={state.tab}
          onChange={(tab) => dispatch({ type: "setTab", tab })}
          wrap
          className="mb-4 px-0 border-[var(--if-line)]"
        />
        <div role="tabpanel" aria-label={state.tab} className="overflow-x-auto">
          <table aria-label="Role permissions" className="w-full min-w-[780px] border-collapse text-left">
            <colgroup>
              <col className="w-[26%]" />
              <col className="w-[38%]" />
              <col className="w-[36%]" />
            </colgroup>
            <thead>
              <tr className={cn(TABLE_ROW, "bg-[var(--if-accent-bg)] text-[var(--if-fg-3)]")}>
                <th className={HEAD_CELL}>Menus</th>
                <th className={HEAD_CELL}>
                  <span className="inline-flex items-center gap-3">
                    <span aria-hidden className={SEP} />
                    Function permissions
                  </span>
                </th>
                <th className={HEAD_CELL}>
                  <span className="inline-flex items-center gap-3">
                    <span aria-hidden className={SEP} />
                    Data permissions
                  </span>
                </th>
              </tr>
            </thead>
            <tbody>
              <tr className={TABLE_ROW}>
                <td className={CELL}>
                  <div className="flex items-center gap-3">
                    <TriCheckbox
                      state={allMenusState}
                      aria-label="All menus"
                      onChange={(checked) => dispatch({ type: "togglePages", hrefs: activeHrefs, checked })}
                    />
                    <span aria-hidden className={SEP} />
                    {activeGroupKeys.length > 0 && (
                      <button
                        type="button"
                        className={EXPAND_BTN}
                        aria-label={allExpanded ? "Collapse all groups" : "Expand all groups"}
                        aria-expanded={allExpanded}
                        onClick={() =>
                          dispatch({ type: "setExpandAll", groupKeys: activeGroupKeys, expanded: !allExpanded })
                        }
                      >
                        {allExpanded ? <Minus size={11} aria-hidden /> : <Plus size={11} aria-hidden />}
                      </button>
                    )}
                    <span className="font-medium">All</span>
                  </div>
                </td>
                <td className={CELL}>
                  <label
                    className={cn(
                      "inline-flex items-center gap-2",
                      hasFunctions ? "cursor-pointer text-[var(--if-fg)]" : "cursor-not-allowed text-[var(--if-fg-3)]",
                    )}
                  >
                    <TriCheckbox
                      state={allFunctionsState}
                      disabled={!hasFunctions}
                      aria-label="All functions"
                      onChange={(checked) =>
                        dispatch({
                          type: "toggleAllFunctions",
                          actionNames: activeFuncs.actionNames,
                          cardKeys: activeFuncs.cardKeys,
                          checked,
                        })
                      }
                    />
                    <span>All</span>
                  </label>
                </td>
                <td className={CELL}>
                  <div
                    role="radiogroup"
                    aria-label="All data permissions"
                    className="flex flex-wrap items-center gap-x-4 gap-y-1.5"
                  >
                    {SCOPES.map((s) => (
                      <label key={s.value} className="inline-flex items-center gap-1.5 cursor-pointer whitespace-nowrap">
                        <input
                          type="radio"
                          name="scope-all"
                          value={s.value}
                          checked={allScope === s.value}
                          onChange={() => dispatch({ type: "setAllScopes", hrefs: activeHrefs, scope: s.value })}
                          className={RADIO}
                        />
                        <span>{s.label}</span>
                      </label>
                    ))}
                  </div>
                </td>
              </tr>

              {activeModel.entries.map((entry) => {
                if (entry.kind === "page") return renderPageRow(entry.page, false);
                const groupHrefs = entry.pages.map((p) => p.href);
                const groupState = triState(groupHrefs.map((h) => state.allowed[h]));
                const isOpen = Boolean(state.expanded[entry.key]);

                return (
                  <Fragment key={entry.key}>
                    <tr className={TABLE_ROW}>
                      <td className={CELL}>
                        <div className="flex items-start gap-3">
                          <div className="mt-0.5 flex items-center gap-3">
                            <TriCheckbox
                              state={groupState}
                              aria-label={entry.title}
                              onChange={(checked) => dispatch({ type: "togglePages", hrefs: groupHrefs, checked })}
                            />
                            <span aria-hidden className={SEP} />
                            <button
                              type="button"
                              className={EXPAND_BTN}
                              aria-label={`${isOpen ? "Collapse" : "Expand"} ${entry.title}`}
                              aria-expanded={isOpen}
                              onClick={() => dispatch({ type: "toggleExpand", groupKey: entry.key })}
                            >
                              {isOpen ? <Minus size={11} aria-hidden /> : <Plus size={11} aria-hidden />}
                            </button>
                          </div>
                          <div className="min-w-0">
                            <div className="text-[var(--if-fg)]">{entry.title}</div>
                            {entry.optIn && (
                              <p title={EXTRA_LABEL} className="mt-1 text-[11px] leading-snug text-[var(--if-fg-3)]">
                                {entry.optIn}
                              </p>
                            )}
                          </div>
                        </div>
                      </td>
                      <td className={cn(CELL, "text-[var(--if-fg-3)]")}>-</td>
                      <td className={cn(CELL, "text-[var(--if-fg-3)]")}>-</td>
                    </tr>
                    {isOpen && entry.pages.map((p) => renderPageRow(p, true))}
                  </Fragment>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>
    </SettingsPanel>
  );
}
