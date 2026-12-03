import { describe, expect, it } from "vitest";

import { fillName, fillNameText, hasScriptPlaceholder } from "./fillName";
import type { PickedTemplate } from "./TemplatePicker";

const tpl = (text: string, displayText = text): PickedTemplate => ({
  source: "local", text, displayText, mediaCount: 0, price: 0, lockedText: false, isWelcome: false,
  media: [], previews: [], taggedUsers: [],
});

describe("fillNameText", () => {
  it.each([
    ["craving for {name} ?", "Tobi", false, "craving for Tobi ?"],
    ["{name}, {name}!", "Mike 🔥", false, "Mike 🔥, Mike 🔥!"],
    ["no token", "Tobi", false, "no token"],
    ["hey {name}", null, false, "hey {name}"],
    ["hey {name}", "   ", false, "hey {name}"],
    ["hey {Name} {NAME}", "Tobi", false, "hey Tobi Tobi"],
    ["hey {name}", "$& $1", false, "hey $& $1"],
    ["<p>hey {name}</p>", "A&B <3", true, "<p>hey A&amp;B &lt;3</p>"],
    ["hey {name}", "A&B <3", false, "hey A&B <3"],
  ])("%j with %j (html=%s)", (text, name, html, want) => {
    expect(fillNameText(text, name, html)).toBe(want);
  });
});

describe("fillName", () => {
  it("fills text plain and displayText escaped", () => {
    const out = fillName(tpl("hi {name}", "<p>hi {name}</p>"), "T&T");
    expect(out.text).toBe("hi T&T");
    expect(out.displayText).toBe("<p>hi T&amp;T</p>");
  });

  it("returns the same object when nothing changes", () => {
    const t = tpl("hi there");
    expect(fillName(t, "Tobi")).toBe(t);
    const u = tpl("hi {name}");
    expect(fillName(u, null)).toBe(u);
  });
});

describe("hasScriptPlaceholder", () => {
  it.each([
    ["hi {NaMe}", true],
    ["hi {CITY}", true],
    ["<p>hi {<strong>name</strong>}</p>", true],
    ["<p>hi &#123;age&#125;</p>", true],
    ["<p>hi <strong>Tobi</strong></p>", false],
    ["hi {other}", false],
  ])("%j", (text, blocked) => {
    expect(hasScriptPlaceholder(text)).toBe(blocked);
  });
});
