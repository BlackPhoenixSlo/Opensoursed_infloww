import { describe, expect, it } from "vitest";

import {
  decodeRememberedFanLanguages, detectFanLanguage, detectionFailed, fanSlot, longTextLanguage, rememberFanLanguage, stickyFanLanguage,
} from "./fanLanguage";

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

const said = (text: string, lang?: string | null) => ({ inbound: true, text, lang });
const german = [
  said("Ich habe heute den ganzen Tag an dich gedacht", "de"),
  said("Was machst du heute Abend noch so Schatz", "de"),
  said("Deine neuen Bilder sind wirklich wunderschön", "de"),
];
const shortTail = [said("ok", "en"), said("ja", "et"), said("mmm", "en"), said("haha", "en")];
const allShort = [said("jaja", "de"), said("okay", "en"), said("hey", "en"), said("lol", "en"), ...shortTail];
const english = [said("how was your day at work today", "en"), said("can't wait to see the new set", "en"), said("you look amazing in that dress", "en")];

describe("longTextLanguage", () => {
  it.each([
    ["German long texts, short English tail", [...german, ...shortTail], "de"],
    ["only short texts", allShort, undefined],
    ["one long text", [german[0], ...shortTail], undefined],
    ["a long text still pending", [...german, said("Wie war dein Tag heute", undefined)], undefined],
    ["long English majority", [german[0], ...english], "en"],
    ["no strict majority", [german[0], german[1], english[0], english[1]], undefined],
    ["Spanish majority, latest long French", [said("hola mi amor como estas", "es"), said("te extraño mucho hoy", "es"), said("bonjour mon amour chéri", "fr")], "es"],
  ])("%s", (_name, items, want) => {
    expect(longTextLanguage(items)).toBe(want);
  });
});

describe("stickyFanLanguage", () => {
  it.each([
    ["German fan, short tail, nothing remembered", null, [...german, ...shortTail], "de", "de"],
    ["German fan, short tail, remembered", "de", [...german, ...shortTail], "de", "de"],
    ["remembered German, all-short tail", "de", allShort, "de", undefined],
    ["nothing remembered, all-short tail", null, allShort, null, undefined],
    ["remembered German, long English majority turns it off", "de", english, "en", "en"],
    ["remembered English stays off on short German", "en", [said("ja", "de"), said("jaja", "de")], "en", undefined],
    ["remembered German, long Spanish majority switches", "de", [said("hola mi amor como estas", "es"), said("te extraño mucho hoy", "es")], "es", "es"],
    ["short-text rule still detects a fresh fan, never remembered", null, [fan("de"), fan("en"), fan("de"), fan("de")], "de", undefined],
    ["short-only Estonian misread is used, never remembered", null, [said("ja", "et"), said("jo", "et")], "et", undefined],
    ["one long German text and a short tail, nothing remembered", null, [said("ja", "et"), said("jo", "et"), german[0], said("ok", "en"), said("haha", "en")], null, undefined],
  ])("%s", (_name, remembered, items, language, remember) => {
    expect(stickyFanLanguage(remembered, items)).toEqual({ language, remember });
  });
});

describe("remembered fan languages", () => {
  it("the cap drops the oldest fan", () => {
    let map = {};
    for (const fanId of [1, 2, 3, 4]) map = rememberFanLanguage(map, fanSlot("a", fanId), "de", 3);
    expect(Object.keys(map)).toEqual(["a:2", "a:3", "a:4"]);
  });

  it("re-remembering a fan makes it newest, so it survives the cap", () => {
    let map = {};
    for (const fanId of [1, 2, 3]) map = rememberFanLanguage(map, fanSlot("a", fanId), "de", 3);
    map = rememberFanLanguage(map, fanSlot("a", 1), "es", 3);
    map = rememberFanLanguage(map, fanSlot("a", 4), "fr", 3);
    expect(map).toEqual({ "a:3": "de", "a:1": "es", "a:4": "fr" });
  });

  it("two fans are independent", () => {
    const map = rememberFanLanguage(rememberFanLanguage({}, fanSlot("a", 1), "de"), fanSlot("a", 2), "es");
    expect([map[fanSlot("a", 1)], map[fanSlot("a", 2)], map[fanSlot("b", 1)]]).toEqual(["de", "es", undefined]);
  });

  it.each([
    ["corrupt JSON", "{oops"],
    ["an array", "[\"de\"]"],
    ["a string", "\"de\""],
    ["nothing", null],
  ])("%s reads as empty", (_name, raw) => {
    expect(decodeRememberedFanLanguages(raw)).toEqual({});
  });

  it("drops non-string languages", () => {
    expect(decodeRememberedFanLanguages(JSON.stringify({ "a:1": "de", "a:2": 3 }))).toEqual({ "a:1": "de" });
  });
});
