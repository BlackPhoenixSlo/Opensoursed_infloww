import { Worker } from "node:worker_threads";

export type CliResult = { status: number; stdout: string; stderr: string };

const SYNC_WORKER_CODE = `
const { parentPort, workerData } = require("node:worker_threads");
const ctrl = new Int32Array(workerData.sab);
const buf = new Uint8Array(workerData.sab, 8);
const ready = import(workerData.url);
parentPort.on("message", async ({ argv, env }) => {
  try {
    const { runCli } = await ready;
    const res = runCli(argv, env);
    const bytes = Buffer.from(JSON.stringify(res), "utf8");
    if (bytes.length > buf.length) throw new Error("output exceeds shared buffer");
    ctrl[1] = bytes.length;
    buf.set(bytes);
    Atomics.store(ctrl, 0, 1);
  } catch (e) {
    const bytes = Buffer.from(JSON.stringify({ status: 1, stdout: "", stderr: String(e) }), "utf8");
    ctrl[1] = Math.min(bytes.length, buf.length);
    buf.set(bytes.subarray(0, ctrl[1]));
    Atomics.store(ctrl, 0, 2);
  }
  Atomics.notify(ctrl, 0);
});
`;

const ASYNC_WORKER_CODE = `
const { parentPort, workerData } = require("node:worker_threads");
const ready = import(workerData.url);
parentPort.on("message", async ({ id, argv, env }) => {
  try {
    const { runCli } = await ready;
    parentPort.postMessage({ id, res: runCli(argv, env) });
  } catch (e) {
    parentPort.postMessage({ id, res: { status: 1, stdout: "", stderr: String(e) } });
  }
});
`;

export function createMirrorCliRunner(scriptUrl: string, recycleAfter = 24) {
  const sab = new SharedArrayBuffer(4 * 1024 * 1024);
  const ctrl = new Int32Array(sab);
  const buf = new Uint8Array(sab, 8);
  let worker: Worker | null = null;
  let calls = 0;

  const stopSync = () => {
    if (!worker) return;
    const old = worker;
    worker = null;
    old.unref();
    void old.terminate();
  };

  const spawnSyncWorker = () => {
    const w = new Worker(SYNC_WORKER_CODE, { eval: true, workerData: { url: scriptUrl, sab } });
    w.on("error", () => {
      if (worker === w) {
        Atomics.store(ctrl, 0, 3);
        Atomics.notify(ctrl, 0);
        worker = null;
      }
    });
    w.on("exit", () => {
      if (worker === w) {
        if (Atomics.load(ctrl, 0) === 0) {
          Atomics.store(ctrl, 0, 3);
          Atomics.notify(ctrl, 0);
        }
        worker = null;
      }
    });
    return w;
  };

  const run = (argv: string[] = [], env: NodeJS.ProcessEnv = process.env): CliResult => {
    if (!worker || calls >= recycleAfter) {
      stopSync();
      worker = spawnSyncWorker();
      calls = 0;
    }
    calls++;
    Atomics.store(ctrl, 0, 0);
    worker.postMessage({ argv, env });
    const waited = Atomics.wait(ctrl, 0, 0, 60_000);
    const state = Atomics.load(ctrl, 0);
    if (waited === "timed-out" || state === 3) {
      stopSync();
      throw new Error(`mirror worker failed (${waited}, state=${state})`);
    }
    const len = ctrl[1];
    return JSON.parse(Buffer.from(buf.subarray(0, len)).toString("utf8")) as CliResult;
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
    w.on("message", ({ res }: { id: number; res: CliResult }) => {
      const done = slot.pending;
      slot.pending = null;
      slot.busy = false;
      if (slot.calls >= recycleAfter * 2) stopSlot(slot);
      done?.resolve(res);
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
