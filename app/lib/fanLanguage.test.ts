import { describe, expect, it } from "vitest";

import { detectFanLanguage, detectionFailed } from "./fanLanguage";

let id = 0;
const fan = (lang?: string | null, text = String(++id)) => ({ inbound: true, lang, text });
const creator = (lang: string) => ({ inbound: false, lang, text: "creator" });

describe("detectFanLanguage", () => {
  it.each([
    ["English majority plus one Spanish", [fan("en"), fan("en"), fan("es"), fan("en")], null],
    ["3 German of 4", [fan("de"), fan("en"), fan("de"), fan("de")], "de"],
    ["one German message", [fan("de")], null],
    ["newer detection pending", [fan("de"), fan("de"), fan(undefined), fan(null)], null],
    ["settled with no translation", [fan("de"), fan("de"), fan(null)], "de"],
    ["duplicate normalized messages vote once", [fan("de", "  JA  "), fan("de", "ja")], null],
    ["two translated and mixed", [fan("de"), fan("en")], null],
    ["one English message", [fan("en")], null],
    ["nothing translated", [fan(undefined), fan("und")], null],
    ["creator messages ignored", [creator("de"), creator("de"), creator("de"), fan("es"), fan("en"), fan("es"), creator("de")], "es"],
    ["creator messages alone", [creator("de"), creator("de"), creator("de"), creator("de")], null],
    ["und ignored", [fan("und"), fan("und"), fan("de"), fan("es")], null],
    ["und does not dilute a majority", [fan("und"), fan("und"), fan("de"), fan("de"), fan("en"), fan("de"), fan("und")], "de"],
    ["Spanish majority with latest French", [fan("es"), fan("es"), fan("fr")], null],
    ["French majority with latest Spanish", [fan("fr"), fan("fr"), fan("es"), fan(null), fan("und")], null],
    ["no strict majority", [fan("de"), fan("de"), fan("es"), fan("es")], null],
    ["only the last 10 inbound count", [...Array(5).fill(fan("de")), ...Array(10).fill(fan("en"))], null],
    ["English only", [fan("en"), fan("en"), fan("en")], null],
  ])("%s", (_name, items, want) => {
    expect(detectFanLanguage(items)).toBe(want);
  });
});

const got = (lang: string | null, text = String(++id)) => ({ inbound: true, lang, text, failed: false });
const lost = (text = String(++id)) => ({ inbound: true, lang: null, text, failed: true });

describe("detectionFailed", () => {
  it.each([
    ["nothing failed", [got("de"), got("de")], false],
    ["English thread with one failed", [got("en"), got("en"), lost(), got("en")], false],
    ["English thread, newest failed", [got("en"), got("en"), got("en"), lost()], false],
    ["all failed", [lost(), lost()], true],
    ["one message, failed", [lost()], false],
    ["German majority with an older failed", [got("de"), lost(), got("de"), got("de")], false],
    ["German thread, newest failed", [got("de"), got("de"), got("de"), lost()], true],
    ["failed entries could tip the majority", [got("de"), got("de"), got("en"), lost(), lost(), got("de")], true],
    ["one English, one failed", [got("en"), lost()], false],
    ["one German, one failed", [got("de"), lost()], true],
    ["failed outside the last 10 inbound", [lost(), lost(), ...Array.from({ length: 10 }, () => got("en"))], false],
    ["no language and one failed", [got("und"), got(null), lost()], false],
    ["creator failures ignored", [{ inbound: false, lang: null, text: "c", failed: true }, got("en"), got("en")], false],
  ])("%s", (_name, items, want) => {
    expect(detectionFailed(items)).toBe(want);
  });
});
