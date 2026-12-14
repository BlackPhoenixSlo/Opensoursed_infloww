import type { PracticeTab } from "./inbox/PracticeInsights";

export type PhoneView = "chat" | "report";

export interface PracticePane {
  open: boolean;
  tab: PracticeTab;
  phone: PhoneView;
}

export type PaneAction =
  | { type: "show"; tab: PracticeTab; phone?: boolean }
  | { type: "tab"; tab: PracticeTab }
  | { type: "toggle"; phone?: boolean }
  | { type: "close" }
  | { type: "toggleScripts"; phone?: boolean }
  | { type: "phone"; view: PhoneView }
  | { type: "jump" };

export const INITIAL_PANE: PracticePane = { open: true, tab: "insights", phone: "chat" };

export function practicePaneReducer(s: PracticePane, a: PaneAction): PracticePane {
  switch (a.type) {
    case "show":
      return { open: true, tab: a.tab, phone: a.tab === "score" || a.phone ? "report" : s.phone };
    case "tab":
      return { ...s, tab: a.tab };
    case "toggle":
      if (!a.phone) return { ...s, open: !s.open };
      return s.open && s.phone === "report" ? { ...s, open: false, phone: "chat" } : { ...s, open: true, phone: "report" };
    case "close":
      return { ...s, open: false, phone: "chat" };
    case "toggleScripts":
      return s.tab === "scripts" && s.open && (!a.phone || s.phone === "report")
        ? { ...s, open: false, phone: "chat" }
        : { ...s, open: true, tab: "scripts", phone: a.phone ? "report" : s.phone };
    case "phone":
      return a.view === "report" ? { open: true, tab: "score", phone: "report" } : { ...s, phone: "chat" };
    case "jump":
      return { ...s, phone: "chat" };
  }
}

export function phonePanes(s: PracticePane): { transcript: boolean; panel: boolean } {
  const report = s.open && s.phone === "report";
  return { transcript: !report, panel: report };
}
