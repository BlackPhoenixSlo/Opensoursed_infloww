import { describe, expect, it } from "vitest";

import {
  ALIAS_LANE_LABEL, aliasLane, BANNED_ALIASES, buildPayload, canSubmit, handleChips, INITIAL_FORM, isTrimmed, leakIdentityFormReducer,
  TRIMMED_NOTE, validate,
  type Action, type LeakIdentityForm,
} from "./leakIdentityForm";
import type { LeakTrimmed } from "./leakCoverage";

const run = (actions: Action[], from: LeakIdentityForm = INITIAL_FORM) => actions.reduce(leakIdentityFormReducer, from);
const adopt = (over: Partial<Extract<Action, { type: "adopt" }>> = {}): Action =>
  ({ type: "adopt", username: "miavale", verified: true, display_name: "Mia Vale", ...over });
const edit = (field: "username" | "display_name" | "instagram" | "x", value: string): Action => ({ type: "edit", field, value });
const valid = run([adopt()]);

describe("leakIdentityFormReducer", () => {
  it("adopt fills the identity and resets the error", () => {
    const s = run([adopt({ aliases: ["mia.vale.x"], instagram: "miavale", x: null }),
      { type: "saveFailed", message: "boom" }, adopt({ username: "other", verified: false })]);
    expect(s).toEqual({ ...INITIAL_FORM, username: "other", verified: false, display_name: "Mia Vale" });
  });

  it.each<[string, Action[], Pick<LeakIdentityForm, "username" | "verified">]>([
    ["a verified handle stays verified while unchanged", [adopt()], { username: "miavale", verified: true }],
    ["clearing a verified handle makes it unverified", [adopt(), edit("username", "")], { username: "", verified: false }],
    ["typing another handle stays unverified", [adopt(), edit("username", ""), edit("username", "miavale")],
      { username: "miavale", verified: false }],
    ["an unverified suggestion stays unverified", [adopt({ username: "", verified: false }), edit("username", "mia")],
      { username: "mia", verified: false }],
  ])("%s", (_name, actions, want) => {
    const s = run(actions);
    expect({ username: s.username, verified: s.verified }).toEqual(want);
  });

  it("aliases add trimmed, skip blanks and remove by index", () => {
    const s = run([adopt(), { type: "addAlias", value: "  mia.v  " }, { type: "addAlias", value: "   " },
      { type: "addAlias", value: "vale.mia" }, { type: "removeAlias", index: 0 }]);
    expect(s.aliases).toEqual(["vale.mia"]);
  });

  it("an edit clears the save error", () => {
    const failed = run([adopt(), { type: "saveFailed", message: "Another Creator in this agency already uses that handle" }]);
    expect(failed.error).toBe("Another Creator in this agency already uses that handle");
    expect(leakIdentityFormReducer(failed, edit("display_name", "Mia")).error).toBeNull();
  });
});

describe("validate", () => {
  const six = ["alias1", "alias2", "alias3", "alias4", "alias5", "alias6"];
  it.each<[string, Action[], keyof ReturnType<typeof validate> | null]>([
    ["the adopted identity is valid", [], null],
    ["handle of 2", [edit("username", "mv")], null],
    ["handle of 64", [edit("username", "a".repeat(64))], null],
    ["handle with _ . -", [edit("username", "mia_vale.x-1")], null],
    ["handle empty", [edit("username", "")], "username"],
    ["handle of 1", [edit("username", "m")], "username"],
    ["handle of 65", [edit("username", "a".repeat(65))], "username"],
    ["handle with a space", [edit("username", "mia vale")], "username"],
    ["handle with @", [edit("username", "@miavale")], "username"],
    ["five aliases", ["alias1", "alias2", "alias3", "alias4", "alias5"].map((value) => ({ type: "addAlias", value }) as Action), null],
    ["six aliases", six.map((value) => ({ type: "addAlias", value }) as Action), "aliases"],
    ["alias of 4", [{ type: "addAlias", value: "mvx1" }], null],
    ["alias of 3", [{ type: "addAlias", value: "mvx" }], "aliases"],
    ["alias of 4 once _ . - are dropped", [{ type: "addAlias", value: "m.v_x-1" }], null],
    ["alias of 3 once _ . - are dropped", [{ type: "addAlias", value: "a.b-c" }], "aliases"],
    ["alias of 3 once %XX decodes", [{ type: "addAlias", value: "a%2Eb_c" }], "aliases"],
    ["alias of 4 with a bad %XX byte", [{ type: "addAlias", value: "abc%FF" }], null],
    ["alias of 3 with a bad %XX byte", [{ type: "addAlias", value: "ab%FF" }], "aliases"],
    ["alias equal to the handle once _ . - are dropped", [{ type: "addAlias", value: "mia.vale" }], "aliases"],
    ["alias twice once _ . - are dropped", [{ type: "addAlias", value: "mia.v" }, { type: "addAlias", value: "miav" }], "aliases"],
    ["alias of 65", [{ type: "addAlias", value: "a".repeat(65) }], "aliases"],
    ["alias on the blocked list", [{ type: "addAlias", value: "OnlyFans" }], "aliases"],
    ["alias twice, other case", [{ type: "addAlias", value: "mia.v" }, { type: "addAlias", value: "MIA.V" }], "aliases"],
    ["alias equal to the handle", [{ type: "addAlias", value: "MiaVale" }], "aliases"],
    ["instagram of 30 with _ .", [edit("instagram", "mia_vale." + "a".repeat(21))], null],
    ["instagram of 31", [edit("instagram", "a".repeat(31))], "instagram"],
    ["instagram with -", [edit("instagram", "mia-vale")], "instagram"],
    ["instagram empty is fine", [edit("instagram", "")], null],
    ["x of 15", [edit("x", "a".repeat(15))], null],
    ["x of 16", [edit("x", "a".repeat(16))], "x"],
    ["x with .", [edit("x", "mia.vale")], "x"],
    ["display name of 64", [edit("display_name", "a".repeat(64))], null],
    ["display name of 65", [edit("display_name", "a".repeat(65))], "display_name"],
  ])("%s", (_name, actions, field) => {
    const errors = validate(run(actions, valid));
    expect(Object.keys(errors)).toEqual(field ? [field] : []);
  });

  it("the blocked list is lowercase and holds the Platform names", () => {
    expect(BANNED_ALIASES).toContain("onlyfans");
    expect(BANNED_ALIASES).toContain("fansly");
    expect(BANNED_ALIASES.every((w) => w === w.toLowerCase())).toBe(true);
  });
});

describe("aliasLane", () => {
  it.each<[string, string, "alone" | "with_handle"]>([
    ["4 characters", "miav", "with_handle"],
    ["5 characters with a digit", "miav1", "alone"],
    ["a plain 5-letter word", "miava", "with_handle"],
    ["a plain 8-letter word", "violetta", "with_handle"],
    ["a plain 9-letter word", "violetbab", "alone"],
    ["accented letters count as letters", "zoé", "with_handle"],
    ["percent-encoded accented letters", "Ren%C3%A9e", "alone"],
    ["decomposed accented letters", "Renée", "alone"],
    ["a Roman numeral remains non-letter", "SampleⅡ", "with_handle"],
    ["apostrophe stays", "O’Neil", "alone"],
    ["emoji stays", "Name🌟", "alone"],
    ["two words", "Mia Vale", "alone"],
    ["underscore is removed", "mia_vale", "alone"],
    ["dot is removed", "mia.vale", "alone"],
    ["hyphen is removed", "mia-vale", "alone"],
    ["5 with _ . - counts 4", "mi.a_v", "with_handle"],
    ["upper case counts the same", "MIAV1", "alone"],
    ["%XX counts once decoded", "mia%2Ev", "with_handle"],
    ["a stray % counts as a character", "mia%v", "alone"],
    ["a bad %XX byte counts as one character", "abc%FF", "with_handle"],
    ["a leading byte-order mark counts as a character", "%EF%BB%BFabcd", "alone"],
    ["a mixed %XX run decodes like the service", "ab%C3%A9%FF", "with_handle"],
    ["a mixed %XX run of 5", "abc%C3%A9%FF", "alone"],
    ["%XX decodes to a letter", "Sam%70le", "alone"],
    ["plain name", "Violet", "with_handle"],
    ["punctuated stage name", "Mara-Lou", "alone"],
    ["letter number", "VioletⅡ", "with_handle"],
    ["other number", "Violet²", "with_handle"],
    ["accented NFC", "Renée", "with_handle"],
    ["leading and trailing spaces", "  Violet  ", "with_handle"],
    ["spaces count in norm", " Abc ", "with_handle"],
    ["Python whitespace", "\u0085Violet\u001f", "with_handle"],
    ["BOM is not Python whitespace", "\ufeffViolet", "alone"],
  ])("%s", (_name, alias, want) => {
    expect(aliasLane(alias)).toBe(want);
  });

  it("labels each lane", () => {
    expect(ALIAS_LANE_LABEL).toEqual({ alone: "Searched on its own", with_handle: "Only with the handle" });
  });
});

describe("canSubmit", () => {
  it.each<[string, Action[], boolean]>([
    ["create, no consent box", [adopt()], true],
    ["changed handle", [adopt(), edit("username", "other")], true],
    ["changed name", [adopt(), edit("display_name", "Other")], true],
    ["changed alias", [adopt(), { type: "addAlias", value: "other" }], true],
    ["changed social", [adopt(), edit("x", "other")], true],
    ["invalid handle", [adopt(), edit("username", "m")], false],
    ["invalid alias", [adopt(), { type: "addAlias", value: "leak" }], false],
  ])("%s", (_name, actions, want) => {
    expect(canSubmit(run(actions))).toBe(want);
  });
});

describe("buildPayload", () => {
  it("sends the trimmed identity and nulls for empty socials, no consent field", () => {
    const s = run([adopt(), edit("display_name", "  Mia Vale "), { type: "addAlias", value: "mia.vale.x" },
      edit("instagram", " miavale "), edit("x", "")]);
    expect(buildPayload(s)).toEqual({
      username: "miavale", verified: true, display_name: "Mia Vale", aliases: ["mia.vale.x"],
      instagram: "miavale", x: null,
    });
  });

  it("an unverified typed handle is sent as typed and unverified", () => {
    const s = run([adopt(), edit("username", ""), edit("username", " mia_v ")]);
    expect(buildPayload(s)).toMatchObject({ username: "mia_v", verified: false });
  });
});

describe("isTrimmed", () => {
  const TRIMMED = [{ field: "alias:1", value: "Mia V" }, { field: "instagram", value: "mia.vale" }];
  it.each<[string, "alias" | "instagram" | "x", string, LeakTrimmed[], boolean]>([
    ["a skipped alias", "alias", "Mia V", TRIMMED, true],
    ["a skipped alias in another case", "alias", " mia v ", TRIMMED, true],
    ["an alias that was searched", "alias", "miavale.x", TRIMMED, false],
    ["skipped Instagram", "instagram", "mia.vale", TRIMMED, true],
    ["Instagram edited since", "instagram", "mia.new", TRIMMED, false],
    ["an alias value under the Instagram field", "x", "mia.vale", TRIMMED, false],
    ["an empty field", "x", "", [{ field: "x", value: "" }], false],
    ["nothing trimmed", "alias", "Mia V", [], false],
  ])("%s", (_label, field, value, trimmed, want) => {
    expect(isTrimmed(trimmed, field, value)).toBe(want);
  });

  it("never says next full search", () => {
    expect(TRIMMED_NOTE.toLowerCase()).not.toContain("next full search");
  });
});

describe("handleChips", () => {
  it.each<[string, Parameters<typeof handleChips>[0], string[]]>([
    ["nothing saved", { aliases: [], instagram: null, x: null }, []],
    ["fields missing", {}, []],
    ["blank strings are not handles", { aliases: ["  "], instagram: " ", x: "" }, []],
    ["Instagram, X, then aliases in order", { aliases: ["Mia V", "miavale.tt"], instagram: "mia.vale", x: "miavale" },
      ["Instagram @mia.vale", "X @miavale", "Mia V", "miavale.tt"]],
    ["a saved @ is not doubled", { instagram: "@mia.vale", x: "@@miavale" }, ["Instagram @mia.vale", "X @miavale"]],
    ["aliases only", { aliases: ["Mia V"] }, ["Mia V"]],
  ])("%s", (_label, identity, want) => {
    expect(handleChips(identity).map((c) => c.label)).toEqual(want);
  });

  it("keys stay unique for repeated alias text", () => {
    const keys = handleChips({ aliases: ["mia", "mia"], instagram: "mia", x: "mia" }).map((c) => c.key);
    expect(new Set(keys).size).toBe(keys.length);
  });
});
