import { dollarsToCents } from "@/lib/format";
import type { BlockRef, Msg, ScriptBlock, ScriptLine, SendBody, VaultId } from "@/lib/training";

export const DEBOUNCE_MS = 6000;
export const PRICE_MIN_CENTS = 300;
export const PRICE_MAX_CENTS = 20000;

export interface Picker {
  media: VaultId[];
  price: string;
  caption: string;
  block: BlockRef | null;
  sending?: boolean;
}

export interface ChatState {
  draft: string;
  inFlight: number;
  armed: boolean;
  seq: number;
  picker: Picker | null;
  error: string | null;
  turnError: string | null;
}

export type Action =
  | { type: "edit"; text: string }
  | { type: "submit"; from: "draft" | "picker" | "script" }
  | { type: "sent"; from?: "draft" | "picker" | "script" }
  | { type: "sendFailed"; error: string; draft?: string }
  | { type: "fanTurnFired" }
  | { type: "fanTurnFailed"; error: string }
  | { type: "openPicker"; prefill?: Partial<Picker> }
  | { type: "closePicker" }
  | { type: "toggleMedia"; id: VaultId }
  | { type: "setPrice"; price: string }
  | { type: "setCaption"; caption: string }
  | { type: "clearError" }
  | { type: "note"; text: string };

export const INITIAL_CHAT: ChatState = { draft: "", inFlight: 0, armed: false, seq: 0, picker: null, error: null, turnError: null };

const EMPTY_PICKER: Picker = { media: [], price: "", caption: "", block: null };

export function trainingChatReducer(s: ChatState, a: Action): ChatState {
  switch (a.type) {
    case "edit":
      return { ...s, draft: a.text, seq: s.armed ? s.seq + 1 : s.seq };
    case "submit":
      return {
        ...s,
        inFlight: s.inFlight + 1,
        error: null,
        draft: a.from === "draft" ? "" : s.draft,
        picker: a.from === "picker" && s.picker ? { ...s.picker, sending: true } : s.picker,
      };
    case "sent":
      return {
        ...s, inFlight: Math.max(0, s.inFlight - 1), armed: true, seq: s.seq + 1, turnError: null,
        picker: a.from === "picker" ? null : s.picker,
      };
    case "sendFailed":
      return {
        ...s,
        inFlight: Math.max(0, s.inFlight - 1),
        error: a.error,
        draft: a.draft !== undefined && !s.draft ? a.draft : s.draft,
        picker: s.picker?.sending ? { ...s.picker, sending: false } : s.picker,
      };
    case "fanTurnFired":
      return s.armed || s.turnError ? { ...s, armed: false, turnError: null } : s;
    case "fanTurnFailed":
      return { ...s, armed: true, turnError: a.error };
    case "openPicker":
      if (s.picker?.sending) return s;
      return { ...s, picker: { ...EMPTY_PICKER, ...a.prefill } };
    case "closePicker":
      if (s.picker?.sending) return s;
      return { ...s, picker: null };
    case "toggleMedia": {
      if (!s.picker || s.picker.sending) return s;
      const has = s.picker.media.includes(a.id);
      return { ...s, picker: { ...s.picker, media: has ? s.picker.media.filter((m) => m !== a.id) : [...s.picker.media, a.id] } };
    }
    case "setPrice":
      return s.picker && !s.picker.sending ? { ...s, picker: { ...s.picker, price: a.price } } : s;
    case "setCaption":
      return s.picker && !s.picker.sending ? { ...s, picker: { ...s.picker, caption: a.caption } } : s;
    case "clearError":
      return s.error === null ? s : { ...s, error: null };
    case "note":
      return { ...s, error: a.text };
  }
}

export const debounceReady = (s: ChatState) => s.armed && s.inFlight === 0 && !s.turnError;

export const canSend = (s: ChatState) => s.draft.trim().length > 0;

export function buildPayload(s: ChatState): SendBody | null {
  const text = s.draft.trim();
  return text ? { text } : null;
}

export function pickerCents(p: Picker): number | null {
  const c = p.price.trim() === "" ? 0 : dollarsToCents(p.price);
  return c === 0 || (c !== null && c >= PRICE_MIN_CENTS && c <= PRICE_MAX_CENTS) ? c : null;
}

export const canSendPicker = (p: Picker | null): p is Picker => !!p && p.media.length > 0 && pickerCents(p) !== null;

export function buildPickerPayload(p: Picker | null): SendBody | null {
  if (!canSendPicker(p)) return null;
  const body: SendBody = { media: p.media, price_cents: pickerCents(p)! };
  if (p.caption.trim()) body.text = p.caption.trim();
  if (p.block) body.block = p.block;
  return body;
}

export function scriptLinePayload(script: string, block: ScriptBlock, line: ScriptLine): SendBody {
  const body: SendBody = { text: line.text, block: { script, n: block.n } };
  if (line.free_media?.length) {
    body.media = line.free_media;
    body.price_cents = 0;
  }
  return body;
}

export function blockSequence(script: string, block: ScriptBlock): SendBody[] {
  const out = block.say.map((l) => scriptLinePayload(script, block, l));
  if (block.card) {
    const card: SendBody = { media: [...block.card.media], price_cents: block.card.price_cents, block: { script, n: block.n } };
    if (block.card.caption.trim()) card.text = block.card.caption.trim();
    out.push(card);
  }
  return out;
}

export function cardPrefill(script: string, block: ScriptBlock): Partial<Picker> | null {
  if (!block.card) return null;
  return {
    media: [...block.card.media],
    price: (block.card.price_cents / 100).toString(),
    caption: block.card.caption,
    block: { script, n: block.n },
  };
}

export const traineePpvs = (msgs: Msg[]) => msgs.filter((m) => m.side === "trainee" && m.price_cents > 0);
