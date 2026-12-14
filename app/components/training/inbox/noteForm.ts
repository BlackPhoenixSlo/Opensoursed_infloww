export interface NoteForm {
  text: string;
  about: string;
}

export type NoteAction =
  | { type: "text"; value: string }
  | { type: "about"; value: string }
  | { type: "saved" };

export const INITIAL_NOTE: NoteForm = { text: "", about: "" };

export function noteFormReducer(s: NoteForm, a: NoteAction): NoteForm {
  switch (a.type) {
    case "text":
      return { ...s, text: a.value };
    case "about":
      return { ...s, about: a.value };
    case "saved":
      return INITIAL_NOTE;
  }
}

export const canSubmit = (s: NoteForm) => !!s.text.trim();

export function buildPayload(s: NoteForm): { text: string; message_id: number | null } | null {
  return canSubmit(s) ? { text: s.text.trim(), message_id: s.about ? Number(s.about) : null } : null;
}
