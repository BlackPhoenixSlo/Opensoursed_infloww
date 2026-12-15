export interface TemplateLinkState {
  status: "loading" | "ready" | "error";
  cell: string | null;
  attempt: number;
}

export type TemplateLinkAction =
  | { type: "resolved"; cell: string | null }
  | { type: "failed" }
  | { type: "retry" };

export function templateLinkInit(cachedControl: string | null): TemplateLinkState {
  return cachedControl
    ? { status: "ready", cell: cachedControl, attempt: 0 }
    : { status: "loading", cell: null, attempt: 0 };
}

export function templateLinkReducer(state: TemplateLinkState, action: TemplateLinkAction): TemplateLinkState {
  switch (action.type) {
    case "resolved":
      return action.cell
        ? { ...state, status: "ready", cell: action.cell }
        : { ...state, status: "error", cell: null };
    case "failed":
      return { ...state, status: "error", cell: null };
    case "retry":
      return { status: "loading", cell: null, attempt: state.attempt + 1 };
  }
}

export function templateHrefFor(
  base: string,
  inCellMode: boolean,
  accountId: string | null,
  link: TemplateLinkState,
): string | null {
  if (!inCellMode) return base;
  if (accountId) return `${base}?account_id=${encodeURIComponent(accountId)}`;
  return link.status === "ready" && link.cell ? `${base}?cell=${encodeURIComponent(link.cell)}` : null;
}
