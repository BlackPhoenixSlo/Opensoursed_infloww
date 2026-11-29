import type { LeakTrimmed } from "./leakCoverage";

export type IdentityField = "username" | "display_name" | "instagram" | "x";

export interface LeakIdentityForm {
  username: string;
  verified: boolean;
  display_name: string;
  aliases: string[];
  instagram: string;
  x: string;
  error: string | null;
}

export type Action =
  | {
    type: "adopt"; username: string; verified: boolean; display_name: string;
    aliases?: string[]; instagram?: string | null; x?: string | null;
  }
  | { type: "edit"; field: IdentityField; value: string }
  | { type: "addAlias"; value: string }
  | { type: "removeAlias"; index: number }
  | { type: "saveFailed"; message: string };

export type LeakIdentityPayload = {
  username: string;
  verified: boolean;
  display_name: string;
  aliases: string[];
  instagram: string | null;
  x: string | null;
};

export const ALIASES_MAX = 5;
const NAME_MAX = 64;
const HANDLE = /^[A-Za-z0-9_.-]{2,64}$/;
const INSTAGRAM = /^[A-Za-z0-9_.]{1,30}$/;
const X_HANDLE = /^[A-Za-z0-9_]{1,15}$/;

// Mirrors BANNED_ALIASES in service/leak_tracker_api.py.
export const BANNED_ALIASES: readonly string[] = [
  "onlyfans", "fansly", "leak", "leaks", "leaked", "nude", "nudes", "naked", "free", "porn", "sexy", "model",
  "official", "babe", "baby", "video", "videos", "photo", "photos", "pics", "content", "premium", "vip",
];

const ALIAS_MIN = 4;
const STRONG_MIN = 5;
const PLAIN_NAME = /^[\p{L}\p{Nl}\p{No}]{1,8}$/u;
const STRIP_SPACE = /^[\p{White_Space}\u001c-\u001f]+|[\p{White_Space}\u001c-\u001f]+$/gu;

export function normAlias(alias: string): string {
  const decoded = alias.replace(/(%[0-9A-Fa-f]{2})+/g, (run) =>
    new TextDecoder("utf-8", { ignoreBOM: true }).decode(Uint8Array.from(run.slice(1).split("%"), (hex) => parseInt(hex, 16))));
  return decoded.toLowerCase().replace(/[_.-]/g, "");
}

export type AliasLane = "alone" | "with_handle";

export function aliasLane(alias: string): AliasLane {
  const length = [...normAlias(alias)].length;
  const plainName = PLAIN_NAME.test(alias.replace(STRIP_SPACE, ""));
  return length >= STRONG_MIN && !plainName ? "alone" : "with_handle";
}

export const ALIAS_LANE_LABEL: Record<AliasLane, string> = {
  alone: "Searched on its own", with_handle: "Only with the handle",
};

export const INITIAL_FORM: LeakIdentityForm = {
  username: "", verified: false, display_name: "", aliases: [], instagram: "", x: "",
  error: null,
};

export function leakIdentityFormReducer(state: LeakIdentityForm, action: Action): LeakIdentityForm {
  switch (action.type) {
    case "adopt":
      return {
        ...INITIAL_FORM,
        username: action.username,
        verified: action.verified && action.username !== "",
        display_name: action.display_name,
        aliases: action.aliases ?? [],
        instagram: action.instagram ?? "",
        x: action.x ?? "",
      };
    case "edit":
      if (action.field === "username") {
        const verified = state.verified && action.value === state.username;
        return edited(state, { username: action.value, verified });
      }
      return edited(state, { [action.field]: action.value });
    case "addAlias": {
      const value = action.value.trim();
      return value ? edited(state, { aliases: [...state.aliases, value] }) : state;
    }
    case "removeAlias":
      return edited(state, { aliases: state.aliases.filter((_, i) => i !== action.index) });
    case "saveFailed":
      return { ...state, error: action.message };
  }
}

export function validate(state: LeakIdentityForm): Partial<Record<"username" | "display_name" | "aliases" | "instagram" | "x", string>> {
  const errors: ReturnType<typeof validate> = {};
  const handle = state.username.trim();
  if (!HANDLE.test(handle)) errors.username = "The handle takes 2–64 letters, numbers, _ . or -";
  if (state.display_name.trim().length > NAME_MAX) errors.display_name = "The display name takes at most 64 characters";
  const taken = new Set([normAlias(handle)]);
  for (const alias of state.aliases) {
    const low = alias.toLowerCase();
    const norm = normAlias(alias);
    if (alias.length < ALIAS_MIN || alias.length > 64) errors.aliases = `"${alias}" must be 4–64 characters`;
    else if ([...norm].length < ALIAS_MIN) errors.aliases = `"${alias}" needs 4 characters besides _ . and -`;
    else if (BANNED_ALIASES.includes(low)) errors.aliases = `"${alias}" is too common to search for`;
    else if (taken.has(norm)) errors.aliases = `"${alias}" is the handle or listed twice`;
    taken.add(norm);
  }
  if (state.aliases.length > ALIASES_MAX) errors.aliases = `At most ${ALIASES_MAX} aliases`;
  const instagram = state.instagram.trim();
  if (instagram && !INSTAGRAM.test(instagram)) errors.instagram = "An Instagram handle takes 1–30 letters, numbers, _ or .";
  const x = state.x.trim();
  if (x && !X_HANDLE.test(x)) errors.x = "An X handle takes 1–15 letters, numbers or _";
  return errors;
}

function edited(state: LeakIdentityForm, fields: Partial<LeakIdentityForm>): LeakIdentityForm {
  return { ...state, ...fields, error: null };
}

export function canSubmit(state: LeakIdentityForm): boolean {
  return Object.keys(validate(state)).length === 0;
}

export function buildPayload(state: LeakIdentityForm): LeakIdentityPayload {
  return {
    username: state.username.trim(),
    verified: state.verified,
    display_name: state.display_name.trim(),
    aliases: state.aliases,
    instagram: state.instagram.trim() || null,
    x: state.x.trim() || null,
  };
}

export const TRIMMED_NOTE = "Skipped in the last full Google search to stay within budget";

export function isTrimmed(trimmed: LeakTrimmed[], field: "alias" | "instagram" | "x", value: string): boolean {
  const v = value.trim().toLowerCase();
  return v !== "" && trimmed.some((t) =>
    (field === "alias" ? t.field.startsWith("alias:") : t.field === field) && t.value.toLowerCase() === v);
}

export type HandleChip = { key: string; label: string };

const at = (v: string) => `@${v.replace(/^@+/, "")}`;

export function handleChips(identity: { aliases?: string[]; instagram?: string | null; x?: string | null }): HandleChip[] {
  const ig = identity.instagram?.trim();
  const x = identity.x?.trim();
  return [
    ...(ig ? [{ key: "instagram", label: `Instagram ${at(ig)}` }] : []),
    ...(x ? [{ key: "x", label: `X ${at(x)}` }] : []),
    ...(identity.aliases ?? []).map((a) => a.trim()).filter(Boolean).map((a, i) => ({ key: `alias:${i}`, label: a })),
  ];
}
