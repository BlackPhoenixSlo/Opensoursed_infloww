import { Worker } from "node:worker_threads";

export type CliResult = { status: number; stdout: string; stderr: string };

// The worker flags its own death (state 3): the main thread sits in Atomics.wait and never sees its error/exit events.
const SYNC_WORKER_CODE = `
const { parentPort, workerData } = require("node:worker_threads");
const ctrl = new Int32Array(workerData.sab);
const buf = new Uint8Array(workerData.sab, 8);
const ready = import(workerData.url);
ready.catch(() => {});
const put = (state, value) => {
  const bytes = Buffer.from(JSON.stringify(value), "utf8");
  if (bytes.length > buf.length) return false;
  ctrl[1] = bytes.length;
  buf.set(bytes);
  Atomics.store(ctrl, 0, state);
  return true;
};
const died = (cause) => {
  if (Atomics.load(ctrl, 0) === 3) return;
  put(3, String(cause).slice(0, 65536));
  Atomics.notify(ctrl, 0);
};
process.on("exit", (code) => died(\`worker exited (code \${code})\`));
process.on("uncaughtException", (e) => {
  died(e && e.stack ? e.stack : e);
  process.exit(1);
});
parentPort.on("message", async ({ argv, env }) => {
  try {
    const { runCli } = await ready;
    if (!put(1, runCli(argv, env))) put(2, "output exceeds shared buffer");
  } catch (e) {
    put(2, String(e).slice(0, 65536));
  }
  Atomics.notify(ctrl, 0);
});
`;

const ASYNC_WORKER_CODE = `
const { parentPort, workerData } = require("node:worker_threads");
const ready = import(workerData.url);
ready.catch(() => {});
parentPort.on("message", async ({ id, argv, env }) => {
  try {
    const { runCli } = await ready;
    parentPort.postMessage({ id, res: runCli(argv, env) });
  } catch (e) {
    parentPort.postMessage({ id, error: String(e) });
  }
});
`;

export function createMirrorCliRunner(scriptUrl: string, recycleAfter = 24) {
  let sync: { worker: Worker; ctrl: Int32Array; buf: Uint8Array } | null = null;
  let calls = 0;

  const stopSync = () => {
    if (!sync) return;
    const old = sync.worker;
    sync = null;
    old.unref();
    void old.terminate();
  };

  const spawnSync = () => {
    const sab = new SharedArrayBuffer(4 * 1024 * 1024);
    const worker = new Worker(SYNC_WORKER_CODE, { eval: true, workerData: { url: scriptUrl, sab } });
    worker.on("error", () => {});
    return { worker, ctrl: new Int32Array(sab), buf: new Uint8Array(sab, 8) };
  };

  const run = (argv: string[] = [], env: NodeJS.ProcessEnv = process.env): CliResult => {
    if (!sync || calls >= recycleAfter || Atomics.load(sync.ctrl, 0) === 3) {
      stopSync();
      sync = spawnSync();
      calls = 0;
    }
    calls++;
    const { worker, ctrl, buf } = sync;
    Atomics.store(ctrl, 0, 0);
    worker.postMessage({ argv, env });
    const waited = Atomics.wait(ctrl, 0, 0, 60_000);
    const state = Atomics.load(ctrl, 0);
    if (state !== 1) {
      const detail = state === 0 ? waited : JSON.parse(Buffer.from(buf.subarray(0, ctrl[1])).toString("utf8"));
      stopSync();
      throw new Error(`mirror worker failed (state=${state}): ${detail}`);
    }
    return JSON.parse(Buffer.from(buf.subarray(0, ctrl[1])).toString("utf8")) as CliResult;
  };

  type PendingJob = { resolve: (res: CliResult) => void; reject: (err: Error) => void };
  type PoolSlot = {
    worker: Worker;
    calls: number;
    busy: boolean;
    pending: PendingJob | null;
  };
  const pool: PoolSlot[] = [];
  const queue: ({ argv: string[]; env: NodeJS.ProcessEnv } & PendingJob)[] = [];
  let nextId = 1;

  const stopSlot = (slot: PoolSlot) => {
    const idx = pool.indexOf(slot);
    if (idx >= 0) pool.splice(idx, 1);
    slot.busy = false;
    slot.worker.unref();
    void slot.worker.terminate();
  };

  const makeSlot = (): PoolSlot => {
    const w = new Worker(ASYNC_WORKER_CODE, { eval: true, workerData: { url: scriptUrl } });
    const slot: PoolSlot = { worker: w, calls: 0, busy: false, pending: null };
    w.on("message", (msg: { id: number; res: CliResult } | { id: number; error: string }) => {
      const done = slot.pending;
      slot.pending = null;
      slot.busy = false;
      if ("error" in msg || slot.calls >= recycleAfter) stopSlot(slot);
      if ("error" in msg) done?.reject(new Error(`mirror worker failed: ${msg.error}`));
      else done?.resolve(msg.res);
      drain();
    });
    w.on("error", (err) => {
      const done = slot.pending;
      slot.pending = null;
      stopSlot(slot);
      done?.reject(err instanceof Error ? err : new Error(String(err)));
      drain();
    });
    w.on("exit", (code) => {
      const done = slot.pending;
      slot.pending = null;
      const idx = pool.indexOf(slot);
      if (idx >= 0) pool.splice(idx, 1);
      slot.busy = false;
      done?.reject(new Error(`mirror worker exited unexpectedly (code ${code})`));
      drain();
    });
    pool.push(slot);
    return slot;
  };

  const drain = () => {
    while (queue.length) {
      let slot = pool.find((s) => !s.busy);
      if (!slot && pool.length < 3) slot = makeSlot();
      if (!slot) return;
      const job = queue.shift()!;
      slot.busy = true;
      slot.calls++;
      slot.pending = { resolve: job.resolve, reject: job.reject };
      slot.worker.postMessage({ id: nextId++, argv: job.argv, env: job.env });
    }
  };

  const runAsync = (argv: string[] = [], env: NodeJS.ProcessEnv = process.env): Promise<CliResult> =>
    new Promise((resolve, reject) => {
      queue.push({ argv, env, resolve, reject });
      drain();
    });

  const close = () => {
    stopSync();
    const err = new Error("mirror runner closed");
    while (queue.length) queue.shift()!.reject(err);
    for (const slot of [...pool]) {
      const done = slot.pending;
      slot.pending = null;
      stopSlot(slot);
      done?.reject(err);
    }
  };

  return { run, runAsync, close };
}
