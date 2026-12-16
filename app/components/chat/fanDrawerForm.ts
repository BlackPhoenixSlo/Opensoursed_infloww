import { DEFAULT_PLATFORM, platformRow, type AccountPlatform } from "@/lib/platformTable";
import { fanSources } from "@/lib/fanName";

export type FormField = "nick" | "notes" | "tags" | "bot";
type Values = Record<FormField, string>;

export interface FanDrawerForm extends Values {
  applied: Values;
  ofWriteError: string | null;
}

export type Action =
  | { type: "adopt"; nick: string; notes: string; tags: string; bot?: string; template?: string }
  | { type: "edit"; field: FormField; value: string }
  | { type: "ofWriteFailed"; field: "nick" | "notes"; site?: string; code?: string }
  | { type: "clearError" };

export const INITIAL_FORM: FanDrawerForm = {
  nick: "", notes: "", tags: "", bot: "",
  applied: { nick: "", notes: "", tags: "", bot: "" },
  ofWriteError: null,
};

const OF_WRITE_ERROR: Record<"nick" | "notes", string> = { nick: "nickname", notes: "note" };
const ofWriteError = (field: "nick" | "notes", site: string = platformRow(DEFAULT_PLATFORM).label, code?: string) =>
  field === "notes" && code === "note_block_twice"
    ? `This fan's ${site} note already holds our team-notes block twice. Fix it on ${site}, then save again.`
    : `Saved locally, but ${site} rejected the ${OF_WRITE_ERROR[field]} change — it may revert on the next sync.`;

export function fanDrawerFormReducer(state: FanDrawerForm, action: Action): FanDrawerForm {
  switch (action.type) {
    case "adopt": {
      const prev = state.applied;
      const fresh: Values = { nick: action.nick, notes: action.notes || (action.template ?? ""), tags: action.tags, bot: action.bot ?? "" };
      // Only untouched fields adopt the fresh value: a late OF read must not clobber an in-progress edit.
      const next: Values = {
        nick: state.nick === prev.nick ? fresh.nick : state.nick,
        notes: state.notes === prev.notes ? fresh.notes : state.notes,
        tags: state.tags === prev.tags ? fresh.tags : state.tags,
        bot: state.bot === prev.bot ? fresh.bot : state.bot,
      };
      const same = (a: Values, b: Values) =>
        a.nick === b.nick && a.notes === b.notes && a.tags === b.tags && a.bot === b.bot;
      if (same(next, state) && same(fresh, prev)) return state;
      return { ...state, ...next, applied: fresh };
    }
    case "edit":
      return { ...state, [action.field]: action.value };
    case "ofWriteFailed":
      return { ...state, ofWriteError: ofWriteError(action.field, action.site, action.code) };
    case "clearError":
      return state.ofWriteError === null ? state : { ...state, ofWriteError: null };
  }
}

// Once the live OF query resolves it wins over the chat-list payload (can be hours stale), even if empty.
export function effectiveFields(
  snapshot: Parameters<typeof fanSources>[1],
  withUser: { displayName?: string | null; notice?: string | null },
  fan: { custom_nickname?: string | null; notes?: string | null } | null | undefined,
): { effectiveNickname: string; effectiveNotes: string } {
  const [profile, crm, row] = fanSources(withUser, snapshot, fan);
  const effectiveNickname = profile?.displayName || row.displayName || crm.customNickname || "";
  const effectiveNotes = profile?.notice || row.notice || fan?.notes || "";
  return { effectiveNickname, effectiveNotes };
}

function sameList(a: string[], b: string[]): boolean {
  if (a.length !== b.length) return false;
  const A = a.slice().sort();
  const B = b.slice().sort();
  return A.every((v, i) => v === B[i]);
}

export function nickPatch(nick: string, saved: string): { custom_nickname: string | null } | null {
  const next = nick.trim();
  if (next === saved.trim()) return null;
  return { custom_nickname: next || null };
}

export function botPatch(
  bot: string, saved: string, nickBefore: string, platform: AccountPlatform | null, ofNickLoaded: boolean,
): { nickname_for_bot: string | null; custom_nickname_if_empty?: string } | null {
  const next = bot.trim();
  if (next === saved.trim()) return null;
  const patch = { nickname_for_bot: next || null };
  return next && platformRow(platform)?.copiesBotNickname && ofNickLoaded && !nickBefore.trim() ? { ...patch, custom_nickname_if_empty: next } : patch;
}

export function ofNickToPush(
  patch: { custom_nickname_if_empty?: string }, savedNick: string | null | undefined,
): string | null {
  const name = patch.custom_nickname_if_empty;
  return name && savedNick === name ? name : null;
}

export function notesPatch(notes: string, saved: string, shown: string = saved): { notes: string | null } | null {
  if (notes === saved || notes === shown) return null;
  return { notes: notes || null };
}

export function tagsPatch(tagsInput: string, saved: string[]): { tags: string[] } | null {
  const next = tagsInput
    .split(",")
    .map((t) => t.trim())
    .filter(Boolean);
  if (sameList(next, saved)) return null;
  return { tags: next };
}
