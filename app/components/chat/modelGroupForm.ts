import type { ModelGroup } from "@/lib/modelGroups";

export type ModelGroupForm = { id: string | null; name: string; accountIds: string[] } | null;

export type Action =
  | { type: "new" }
  | { type: "edit"; group: ModelGroup }
  | { type: "rename"; name: string }
  | { type: "toggle"; accountId: string }
  | { type: "selectAll"; accountIds: string[] }
  | { type: "deselectAll" }
  | { type: "close" };

export function modelGroupFormReducer(state: ModelGroupForm, action: Action): ModelGroupForm {
  switch (action.type) {
    case "new":
      return { id: null, name: "", accountIds: [] };
    case "edit":
      return { id: action.group.id, name: action.group.name, accountIds: [...action.group.accountIds] };
    case "rename":
      return state && { ...state, name: action.name };
    case "toggle": {
      if (!state) return state;
      const on = state.accountIds.includes(action.accountId);
      return {
        ...state,
        accountIds: on ? state.accountIds.filter((id) => id !== action.accountId) : [...state.accountIds, action.accountId],
      };
    }
    case "selectAll":
      return state && {
        ...state,
        accountIds: [...state.accountIds, ...action.accountIds.filter((id) => !state.accountIds.includes(id))],
      };
    case "deselectAll":
      return state && { ...state, accountIds: [] };
    case "close":
      return null;
  }
}

export function canSubmit(form: ModelGroupForm): boolean {
  return !!form && form.name.trim() !== "" && form.accountIds.length > 0;
}

export function buildPayload(form: ModelGroupForm, newId: () => string): ModelGroup | null {
  if (!form || !canSubmit(form)) return null;
  return { id: form.id ?? newId(), name: form.name.trim(), accountIds: form.accountIds };
}
