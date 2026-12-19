import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";

import { IDLE_TOAST_TYPES } from "../lib/eventBusReducer";
import { ANY_SCOPE_TYPES, MONEY_TOAST_TYPES } from "../lib/sseShare";
import { ANY_SCOPE, MONEY, UNRINGED } from "./fakeRelay";

const DECIDE = readFileSync(resolve(__dirname, "../../service/events_decide.py"), "utf8");

function pySet(name: string): string[] {
  const body = DECIDE.match(new RegExp(`^${name} = frozenset\\(\\{([^}]*)\\}\\)`, "m"))?.[1];
  if (body === undefined) throw new Error(`${name} not found in events_decide.py`);
  return [...body.matchAll(/"([^"]+)"/g)].map((m) => m[1]).sort();
}

describe("fakeRelay mirrors service/events_decide.py", () => {
  it.each([
    ["MONEY_TOAST_TYPES", MONEY],
    ["MONEY_TOAST_TYPES", MONEY_TOAST_TYPES],
    ["UNRINGED_TYPES", UNRINGED],
    ["ANY_SCOPE_TYPES", ANY_SCOPE],
    ["ANY_SCOPE_TYPES", ANY_SCOPE_TYPES],
  ] as const)("%s", (name, mirror) => {
    expect([...mirror].sort()).toEqual(pySet(name));
  });
});

it("app IDLE_TOAST_TYPES mirrors service/events_decide.py", () => {
  expect([...IDLE_TOAST_TYPES].sort()).toEqual([...pySet("MONEY_TOAST_TYPES"), ...pySet("SUB_TOAST_TYPES")].sort());
});
