import { describe, expect, it } from "vitest";

import {
  buildPayload, canSubmit, editDefaultNotesReducer, labelsLength, splitLabels,
} from "./editDefaultNotesForm";

const ALIASES = { recent: "recent_events", intr: "hobbies", job: "job", work: "job", rel: "relationship", kinks: "fetishes", age: "his_age" };

describe("editDefaultNotesReducer", () => {
  it.each([
    ["edit replaces the text", { type: "edit", text: "Age:" }, "Age:"],
    ["reset puts the built-in layout back", { type: "reset", builtIn: "Recent:\nJob:" }, "Recent:\nJob:"],
  ] as const)("%s", (_n, action, text) => {
    expect(editDefaultNotesReducer({ text: "Old:" }, action)).toEqual({ text });
  });
});

describe("splitLabels", () => {
  it.each([
    ["default layout is all AI", "Recent:\nIntr:\nJob:\nRel:\nKinks:", ["Recent", "Intr", "Job", "Rel", "Kinks"], []],
    ["unknown labels are the chatter's", "Age:\nOthers:\nJOB:", ["Age", "JOB"], ["Others"]],
    ["a second alias of the same fact is the chatter's", "Job:\nWork:", ["Job"], ["Work"]],
    ["blank lines and lines without a colon", "\nJob:\nfree text\n  \n", ["Job"], ["free text"]],
    ["a repeated label is one line", "Job:\njob:\nOthers:\nOthers:", ["Job"], ["Others"]],
    ["a label without a colon is the chatter's", "Notes\nAge", ["Age"], ["Notes"]],
    ["empty box", "", [], []],
  ])("%s", (_n, text, ai, you) => {
    expect(splitLabels(text, ALIASES)).toEqual({ ai, you });
  });
});

describe("labelsLength / canSubmit / buildPayload", () => {
  it.each([
    ["Job: Pilot\nAge:", "Job:\nAge:".length],
    ["", 0],
    ["x".repeat(90) + ":", 91],
  ])("labelsLength(%j)", (text, n) => expect(labelsLength(text)).toBe(n));

  it.each([
    ["Age:", true],
    ["", false],
    ["  \n ", false],
  ])("canSubmit(%j) = %s", (text, ok) => expect(canSubmit({ text })).toBe(ok));

  it.each([
    ["trims the layout", "\nAge:\nJob:\n\n", "Age:\nJob:"],
    ["the built-in layout is stored as unset", "Recent:\nJob:\n", ""],
  ])("buildPayload %s", (_n, text, saved) => {
    expect(buildPayload({ text }, "Recent:\nJob:")).toEqual({ default_fan_note: saved });
  });
});
