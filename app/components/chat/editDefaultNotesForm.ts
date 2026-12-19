export const LABELS_WARN_CHARS = 80;

export interface EditDefaultNotesForm {
  text: string;
}

export type Action = { type: "edit"; text: string } | { type: "reset"; builtIn: string };

export function editDefaultNotesReducer(state: EditDefaultNotesForm, action: Action): EditDefaultNotesForm {
  switch (action.type) {
    case "edit":
      return { text: action.text };
    case "reset":
      return { text: action.builtIn };
  }
}

const labelOf = (line: string) => line.split(":", 1)[0].trim();
const labelsIn = (text: string) => text.split("\n").map(labelOf).filter(Boolean);

export function splitLabels(text: string, aliases: Record<string, string>): { ai: string[]; you: string[] } {
  const ai: string[] = [];
  const you: string[] = [];
  const seen = new Set<string>();
  for (const label of labelsIn(text)) {
    const fact = aliases[label.toLowerCase()];
    if (fact && !seen.has(fact)) {
      seen.add(fact);
      ai.push(label);
    } else {
      you.push(label);
    }
  }
  return { ai, you };
}

export const labelsLength = (text: string) => labelsIn(text).map((l) => `${l}:`).join("\n").length;

export const canSubmit = (state: EditDefaultNotesForm) => state.text.trim() !== "";

export const buildPayload = (state: EditDefaultNotesForm) => ({ default_fan_note: state.text.trim() });
