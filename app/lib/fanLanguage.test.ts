import { describe, expect, it } from "vitest";

import { detectFanLanguage } from "./fanLanguage";

const fan = (lang?: string | null) => ({ inbound: true, lang });
const creator = (lang: string) => ({ inbound: false, lang });

describe("detectFanLanguage", () => {
  it.each([
    ["English majority plus one Spanish", [fan("en"), fan("en"), fan("es"), fan("en")], null],
    ["3 German of 4", [fan("de"), fan("en"), fan("de"), fan("de")], "de"],
    ["one German message", [fan("de")], null],
    ["two German, rest untranslated", [fan("de"), fan("de"), fan(undefined), fan(null)], "de"],
    ["two translated and mixed", [fan("de"), fan("en")], null],
    ["one English message", [fan("en")], null],
    ["nothing translated", [fan(undefined), fan("und")], null],
    ["creator messages ignored", [creator("de"), creator("de"), creator("de"), fan("es"), fan("es"), fan("en")], "es"],
    ["creator messages alone", [creator("de"), creator("de"), creator("de"), creator("de")], null],
    ["und ignored", [fan("und"), fan("und"), fan("de"), fan("es")], null],
    ["und does not dilute a majority", [fan("und"), fan("und"), fan("de"), fan("de"), fan("de"), fan("en")], "de"],
    ["no strict majority", [fan("de"), fan("de"), fan("es"), fan("es")], null],
    ["only the last 10 inbound count", [...Array(5).fill(fan("de")), ...Array(10).fill(fan("en"))], null],
    ["English only", [fan("en"), fan("en"), fan("en")], null],
  ])("%s", (_name, items, want) => {
    expect(detectFanLanguage(items)).toBe(want);
  });
});
