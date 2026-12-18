import { describe, expect, it } from "vitest";
import { parseCliMaxWorkers, resolveVitestMaxWorkers } from "./vitestWorkers";

describe("resolveVitestMaxWorkers", () => {
  it.each([
    [["node", "vitest", "run", "--maxWorkers=2"], 2],
    [["node", "vitest", "run", "--maxWorkers", "4"], 4],
    [["node", "vitest", "run", "--max-workers=3"], 3],
    [["node", "vitest", "run", "--max-workers", "5"], 5],
    [["node", "vitest", "run", "--maxWorkers=6", "--maxWorkers=2"], 2],
    [["node", "vitest", "run", "--maxWorkers=0"], undefined],
    [["node", "vitest", "run", "--", "--maxWorkers=2"], undefined],
    [["node", "vitest", "run"], undefined],
  ] as const)("parses CLI flags %j -> %s", (argv, want) => {
    expect(parseCliMaxWorkers(argv)).toBe(want);
  });

  it("prefers CLI flag over env and fallback", () => {
    expect(resolveVitestMaxWorkers(["node", "vitest", "run", "--maxWorkers=2"], { RUN_TESTS_VITEST_WORKERS: "10" })).toBe(2);
    expect(resolveVitestMaxWorkers(["node", "vitest", "run", "--maxWorkers", "4"], {})).toBe(4);
  });

  it("uses RUN_TESTS_VITEST_WORKERS when CLI flag is absent", () => {
    expect(resolveVitestMaxWorkers(["node", "vitest", "run"], { RUN_TESTS_VITEST_WORKERS: "12" })).toBe(12);
    expect(resolveVitestMaxWorkers(["node", "vitest", "run"], { RUN_TESTS_VITEST_WORKERS: "6", RUN_TESTS_JOBS: "12" })).toBe(6);
    expect(resolveVitestMaxWorkers(["node", "vitest", "run"], { RUN_TESTS_VITEST_WORKERS: "bad" })).toBe(6);
  });

  it("falls back to RUN_TESTS_JOBS capped at 9 when RUN_TESTS_VITEST_WORKERS is absent", () => {
    expect(resolveVitestMaxWorkers(["node", "vitest", "run"], { RUN_TESTS_JOBS: "12" })).toBe(9);
    expect(resolveVitestMaxWorkers(["node", "vitest", "run"], { RUN_TESTS_JOBS: "8" })).toBe(8);
    expect(resolveVitestMaxWorkers(["node", "vitest", "run"], { RUN_TESTS_JOBS: "bad" })).toBe(6);
  });

  it("defaults to 6 when neither CLI nor env is set", () => {
    expect(resolveVitestMaxWorkers(["node", "vitest", "run"], {})).toBe(6);
  });
});
