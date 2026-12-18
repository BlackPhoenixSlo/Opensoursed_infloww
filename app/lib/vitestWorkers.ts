export function parseCliMaxWorkers(argv: readonly string[]): number | undefined {
  let found: number | undefined;
  for (let i = 0; i < argv.length; i++) {
    const arg = argv[i];
    if (arg === "--") break;
    const eq = /^--max-?[Ww]orkers=(\d+)$/.exec(arg);
    if (eq) {
      const n = Number(eq[1]);
      if (Number.isInteger(n) && n > 0) found = n;
      continue;
    }
    if ((arg === "--maxWorkers" || arg === "--max-workers") && i + 1 < argv.length) {
      const next = argv[i + 1];
      if (/^\d+$/.test(next)) {
        const n = Number(next);
        if (Number.isInteger(n) && n > 0) found = n;
        i++;
      }
    }
  }
  return found;
}

export function resolveVitestMaxWorkers(
  argv: readonly string[],
  env: Readonly<Record<string, string | undefined>>,
  fallback = 6,
): number {
  const cli = parseCliMaxWorkers(argv);
  if (cli !== undefined) return cli;
  const fromEnv = Number(env.RUN_TESTS_VITEST_WORKERS);
  if (Number.isInteger(fromEnv) && fromEnv > 0) return fromEnv;
  const fromJobs = Number(env.RUN_TESTS_JOBS);
  if (Number.isInteger(fromJobs) && fromJobs > 0) return Math.min(fromJobs, 9);
  return fallback;
}
