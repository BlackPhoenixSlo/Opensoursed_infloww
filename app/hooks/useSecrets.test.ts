import { createElement } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";

import SecretKeyField from "@/components/setup/SecretKeyField";
import type { RelayPart } from "@/lib/cellRelays";
import { mergeSecrets, type SecretKeyStatus, type SecretsResp } from "./useSecrets";

const entry = (over: Partial<SecretKeyStatus> = {}): SecretKeyStatus => ({
  label: "TypeSafe API key (Jev)",
  group: "AI models",
  secret: true,
  multiline: false,
  help: "help",
  set: false,
  clearable: false,
  source: "unset",
  hint: "",
  ...over,
});

const part = (cell: string | null, keys: Record<string, SecretKeyStatus>, control = cell === "s01" || cell === null): RelayPart<SecretsResp> => ({
  cell,
  control,
  ok: true,
  value: { keys },
});

const down = (cell: string, control = false): RelayPart<SecretsResp> => ({
  cell,
  control,
  ok: false,
  error: new Error("502"),
});

afterEach(() => cleanup());

describe("mergeSecrets", () => {
  it("passes through single non-cell answer", () => {
    const solo = { K: entry({ set: true, source: "store", clearable: true, hint: "sk-…1234" }) };
    expect(mergeSecrets([part(null, solo)])).toEqual({ keys: solo });
  });

  it.each<[string, RelayPart<SecretsResp>[], SecretKeyStatus]>([
    [
      "all Cells set",
      [
        part("s01", { K: entry({ set: true, source: "env", hint: "ts-…1111" }) }),
        part("s02", { K: entry({ set: true, source: "env", hint: "ts-…1111" }) }),
      ],
      entry({ set: true, source: "env", hint: "ts-…1111", clearable: false }),
    ],
    [
      "all Cells unset",
      [part("s01", { K: entry() }), part("s02", { K: entry() })],
      entry(),
    ],
    [
      "set on data Cells s02-s05 and unset on Control s01 -> set with unsetCells ['s01']",
      [
        part("s01", { K: entry() }),
        part("s02", { K: entry({ set: true, source: "env", hint: "ts-…abcd" }) }),
        part("s03", { K: entry({ set: true, source: "env", hint: "ts-…abcd" }) }),
      ],
      entry({ set: true, source: "env", hint: "ts-…abcd", clearable: false, unsetCells: ["s01"] }),
    ],
    [
      "set on Control s01-s04 and unset on s05 -> set with unsetCells ['s05']",
      [
        part("s01", { K: entry({ set: true, source: "env", hint: "ts-…abcd" }) }),
        part("s05", { K: entry() }),
      ],
      entry({ set: true, source: "env", hint: "ts-…abcd", clearable: false, unsetCells: ["s05"] }),
    ],
    [
      "clearable true if any Cell has store copy",
      [
        part("s01", { K: entry({ set: true, source: "env", clearable: false, hint: "ts-…1111" }) }),
        part("s02", { K: entry({ set: true, source: "store", clearable: true, hint: "ts-…1111" }) }),
      ],
      entry({ set: true, source: "env", clearable: true, hint: "ts-…1111" }),
    ],
    [
      "one down Cell still merges answered Cells",
      [
        part("s01", { K: entry() }),
        down("s02"),
        part("s03", { K: entry({ set: true, source: "store", clearable: true, hint: "ts-…9999" }) }),
      ],
      entry({ set: true, source: "store", clearable: true, hint: "ts-…9999", unsetCells: ["s01"] }),
    ],
  ])("%s", (_name, parts, want) => {
    expect(mergeSecrets(parts)).toEqual({ keys: { K: want } });
  });
});

describe("SecretKeyField drift badge", () => {
  it("shows warning badge listing missing Cells when unsetCells is present", () => {
    render(createElement(SecretKeyField, {
      name: "TYPESAFE_API_KEY",
      k: entry({ set: true, source: "env", hint: "ts-…abcd", unsetCells: ["s01"] }),
      value: "",
      setField: vi.fn(),
      clear: vi.fn(),
      pending: false,
    }));
    expect(screen.getByText("set · missing on s01")).toBeInTheDocument();
  });
});
