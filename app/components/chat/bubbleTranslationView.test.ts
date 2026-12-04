import { expect, it } from "vitest";
import type { BubbleTranslation } from "@/hooks/useTranslations";
import { bubbleTranslationView, type BubbleTranslationView } from "./bubbleTranslationView";
import { TRANSLATE_MAX } from "./outboundSend";

it.each<[boolean, string, BubbleTranslation | null | undefined, BubbleTranslationView]>([
  [false, "Hola", { text: "Hello", lang: "es" }, { kind: "off" }],
  [true, "", undefined, { kind: "off" }],
  [true, "Hola", undefined, { kind: "pending" }],
  [true, "Hola", null, { kind: "failed" }],
  [true, "Hello", { text: "Hi", lang: "en-US" }, { kind: "same" }],
  [true, "Hola", { text: " HOLA ", lang: "es" }, { kind: "same" }],
  [true, "Hola", { text: "Hello", lang: "es" }, { kind: "shown", text: "Hello", partial: false }],
  [true, ` ${"a".repeat(TRANSLATE_MAX)} `, { text: "Hello", lang: "es" }, { kind: "shown", text: "Hello", partial: false }],
  [true, "a".repeat(TRANSLATE_MAX + 1), { text: "Hello", lang: "es" }, { kind: "shown", text: "Hello", partial: true }],
])("resolves enabled=%s for %j with entry %j", (enabled, original, entry, expected) => {
  expect(bubbleTranslationView(enabled, original, entry, "en")).toEqual(expected);
});
