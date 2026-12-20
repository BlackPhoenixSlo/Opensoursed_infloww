import {
  FANSLY_PAGES,
  FANVUE_PAGES,
  isDivider,
  isGroup,
  isPermissionPage,
  PERMISSION_PAGES,
  PRIVACY_PAGES,
  SIDEBAR,
  type NavNode,
} from "@/lib/nav";
import { CARD_PERMISSIONS, pageCards } from "@/lib/dashboardCards";
import { PAGE_ACTIONS, pageActions } from "@/lib/permissionActions";

export type Scope = "all" | "subordinates" | "team" | "self";

export interface PermissionRole {
  id: string;
  name: string;
  description: string;
  permissions: Record<string, boolean>;
  scope: Scope;
  scopes?: Record<string, Scope>;
  disabled?: boolean;
}

export const PLATFORM_TABS = ["General", "OnlyFans", "Fansly", "Fanvue", "Privacy"] as const;
export type PermissionTab = (typeof PLATFORM_TABS)[number];

export interface PageItem {
  label: string;
  href: string;
}

export type TabEntry =
  | { kind: "page"; page: PageItem }
  | { kind: "group"; key: string; title: string; pages: PageItem[]; optIn?: string };

export interface PermissionTabModel {
  tab: PermissionTab;
  entries: TabEntry[];
}

export type TriCheckState = "checked" | "unchecked" | "indeterminate";

export const PAGE_HREFS = [...PERMISSION_PAGES];

export const SCOPES: readonly { value: Scope; label: string }[] = [
  { value: "all", label: "All data" },
  { value: "subordinates", label: "Self and subordinates" },
  { value: "team", label: "Self and teammates (same Creators)" },
  { value: "self", label: "Data about self" },
];

export const optInNote = (except: string[]) =>
  `Off for chatters by default${except.length ? `, except ${except.join(", ")}` : ""}. Tick a page to let this role open it; it applies while Enforce role permissions is on.`;

export const actionOf = (key: string) => key.slice(key.indexOf("#") + 1);

export const actionKeys = (on: Record<string, boolean>) =>
  Object.fromEntries(Object.keys(PAGE_ACTIONS).map((key) => [key, on[actionOf(key)]]));

export function permissionTabs(sidebar: NavNode[] = SIDEBAR): PermissionTabModel[] {
  const general: TabEntry[] = [];
  const onlyFans: TabEntry[] = [];
  for (const n of sidebar) {
    if (isDivider(n)) continue;
    if (!isGroup(n)) {
      if (isPermissionPage(n)) general.push({ kind: "page", page: { label: n.label, href: n.href } });
      continue;
    }
    const pages = n.children.filter(isPermissionPage).map(({ label, href }) => ({ label, href }));
    if (pages.length === 0) continue;
    const entry: TabEntry = {
      kind: "group",
      key: `${n.label === "OF Manager" ? "OnlyFans" : "General"}:${n.label}`,
      title: n.label,
      pages,
      ...(n.chatterOptIn
        ? { optIn: optInNote(n.children.filter((c) => c.notOptIn && !c.chatterHidden).map((c) => c.label)) }
        : {}),
    };
    if (n.label === "OF Manager") onlyFans.push(entry);
    else general.push(entry);
  }
  return [
    { tab: "General", entries: general },
    { tab: "OnlyFans", entries: onlyFans },
    {
      tab: "Fansly",
      entries: [{ kind: "group", key: "Fansly:Fansly Manager", title: "Fansly Manager", pages: FANSLY_PAGES.map(({ label, href }) => ({ label, href })) }],
    },
    {
      tab: "Fanvue",
      entries: [{ kind: "group", key: "Fanvue:Fanvue Manager", title: "Fanvue Manager", pages: FANVUE_PAGES.map(({ label, href }) => ({ label, href })) }],
    },
    {
      tab: "Privacy",
      entries: [{ kind: "group", key: "Privacy:Privacy Manager", title: "Privacy Manager", pages: PRIVACY_PAGES.map(({ label, href }) => ({ label, href })) }],
    },
  ];
}

export function tabPageHrefs(model: PermissionTabModel): string[] {
  return model.entries.flatMap((e) => (e.kind === "page" ? [e.page.href] : e.pages.map((p) => p.href)));
}

export function tabGroupKeys(model: PermissionTabModel): string[] {
  return model.entries.flatMap((e) => (e.kind === "group" ? [e.key] : []));
}

export function tabFunctionKeys(model: PermissionTabModel): { actionNames: string[]; cardKeys: string[] } {
  const actionSet = new Set<string>();
  const cardSet = new Set<string>();
  for (const href of tabPageHrefs(model)) {
    for (const [key] of pageActions(href)) actionSet.add(actionOf(key));
    for (const [key] of pageCards(href)) cardSet.add(key);
  }
  return { actionNames: [...actionSet], cardKeys: [...cardSet] };
}

export function triState(values: readonly boolean[]): TriCheckState {
  if (values.length === 0) return "unchecked";
  let on = 0;
  for (const v of values) if (v) on += 1;
  if (on === 0) return "unchecked";
  if (on === values.length) return "checked";
  return "indeterminate";
}

export function commonScope(scopes: Readonly<Record<string, Scope>>, hrefs: readonly string[]): Scope | null {
  if (hrefs.length === 0) return null;
  const first = scopes[hrefs[0]];
  if (!first) return null;
  return hrefs.every((h) => scopes[h] === first) ? first : null;
}

export interface PermissionEditorState {
  tab: PermissionTab;
  allowed: Record<string, boolean>;
  actions: Record<string, boolean>;
  cards: Record<string, boolean>;
  scopes: Record<string, Scope>;
  expanded: Record<string, boolean>;
}

export type PermissionEditorAction =
  | { type: "setTab"; tab: PermissionTab }
  | { type: "togglePage"; href: string; checked: boolean }
  | { type: "togglePages"; hrefs: readonly string[]; checked: boolean }
  | { type: "toggleAction"; action: string; checked: boolean }
  | { type: "toggleCard"; key: string; checked: boolean }
  | { type: "toggleAllFunctions"; actionNames: readonly string[]; cardKeys: readonly string[]; checked: boolean }
  | { type: "setPageScope"; href: string; scope: Scope }
  | { type: "setAllScopes"; hrefs: readonly string[]; scope: Scope }
  | { type: "toggleExpand"; groupKey: string }
  | { type: "setExpandAll"; groupKeys: readonly string[]; expanded: boolean };

export function initPermissionEditorState(
  role: PermissionRole,
  tabs: readonly PermissionTabModel[] = permissionTabs(),
): PermissionEditorState {
  const allowed = Object.fromEntries(PAGE_HREFS.map((href) => [href, role.permissions[href] === true]));
  const actions: Record<string, boolean> = {};
  for (const key of Object.keys(PAGE_ACTIONS)) {
    const name = actionOf(key);
    actions[name] = actions[name] !== false && role.permissions[key] !== false;
  }
  const cards = Object.fromEntries(
    Object.keys(CARD_PERMISSIONS).map((key) => [key, role.permissions[key] !== false]),
  );
  const scopes = Object.fromEntries(
    PAGE_HREFS.map((href) => [href, role.scopes?.[href] ?? role.scope]),
  ) as Record<string, Scope>;
  const expanded: Record<string, boolean> = {};
  for (const t of tabs) {
    const keys = tabGroupKeys(t);
    const autoOpen = t.tab !== "General" && keys.length === 1;
    for (const k of keys) expanded[k] = autoOpen;
  }
  return { tab: PLATFORM_TABS[0], allowed, actions, cards, scopes, expanded };
}

export function permissionEditorReducer(
  state: PermissionEditorState,
  action: PermissionEditorAction,
): PermissionEditorState {
  switch (action.type) {
    case "setTab":
      return state.tab === action.tab ? state : { ...state, tab: action.tab };
    case "togglePage":
      return state.allowed[action.href] === action.checked
        ? state
        : { ...state, allowed: { ...state.allowed, [action.href]: action.checked } };
    case "togglePages": {
      if (action.hrefs.length === 0) return state;
      const next = { ...state.allowed };
      let changed = false;
      for (const href of action.hrefs) {
        if (next[href] !== action.checked) {
          next[href] = action.checked;
          changed = true;
        }
      }
      return changed ? { ...state, allowed: next } : state;
    }
    case "toggleAction":
      return state.actions[action.action] === action.checked
        ? state
        : { ...state, actions: { ...state.actions, [action.action]: action.checked } };
    case "toggleCard":
      return state.cards[action.key] === action.checked
        ? state
        : { ...state, cards: { ...state.cards, [action.key]: action.checked } };
    case "toggleAllFunctions": {
      const nextActions = { ...state.actions };
      const nextCards = { ...state.cards };
      let changed = false;
      for (const name of action.actionNames) {
        if (nextActions[name] !== action.checked) {
          nextActions[name] = action.checked;
          changed = true;
        }
      }
      for (const key of action.cardKeys) {
        if (nextCards[key] !== action.checked) {
          nextCards[key] = action.checked;
          changed = true;
        }
      }
      return changed ? { ...state, actions: nextActions, cards: nextCards } : state;
    }
    case "setPageScope":
      return state.scopes[action.href] === action.scope
        ? state
        : { ...state, scopes: { ...state.scopes, [action.href]: action.scope } };
    case "setAllScopes": {
      const next = { ...state.scopes };
      let changed = false;
      for (const href of action.hrefs) {
        if (next[href] !== action.scope) {
          next[href] = action.scope;
          changed = true;
        }
      }
      return changed ? { ...state, scopes: next } : state;
    }
    case "toggleExpand":
      return { ...state, expanded: { ...state.expanded, [action.groupKey]: !state.expanded[action.groupKey] } };
    case "setExpandAll": {
      const next = { ...state.expanded };
      let changed = false;
      for (const k of action.groupKeys) {
        if (Boolean(next[k]) !== action.expanded) {
          next[k] = action.expanded;
          changed = true;
        }
      }
      return changed ? { ...state, expanded: next } : state;
    }
  }
}

export function buildRolePayload(role: PermissionRole, state: PermissionEditorState): PermissionRole {
  const granted = new Set(PAGE_HREFS.filter((h) => state.allowed[h]).map((h) => state.scopes[h]));
  const narrow = [...granted].filter((s) => s !== "all");
  const scope: Scope = narrow.length === 1 ? narrow[0] : narrow.length === 0 && granted.size ? "all" : "self";
  return {
    ...role,
    permissions: {
      ...role.permissions,
      ...state.allowed,
      ...actionKeys(state.actions),
      ...state.cards,
    },
    scope,
    scopes: {
      ...role.scopes,
      ...state.scopes,
    },
  };
}
