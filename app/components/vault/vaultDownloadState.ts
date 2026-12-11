import type { DlState } from "./vaultDownloadReducer";

export const initialDownloadState: DlState = {
  phase: "idle", mode: null, label: "", accountId: "", creator: "", folder: null, savedAt: null, items: [],
  directAllowed: false, directStrikes: 0, sink: "folder", batches: [], links: "none", runError: "", note: "",
  picking: false, pickFor: "", claim: 0, attempt: 0, jobId: 0, retryOf: null, seq: 0, jobs: [], paused: false, finished: [],
};
