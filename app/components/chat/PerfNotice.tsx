"use client";

import { useEffect, useState, useSyncExternalStore } from "react";

import { perfCaptureOn, perfCaptureSubscribe } from "@/lib/perfLog";
import { cn } from "@/lib/utils";

export const PERF_NOTICE = "To find slow spots, we time how long screens and clicks take. We never store what you type or your messages.";
const KEY = "chatterly:perf_notice_seen";

function seen(): boolean {
  try {
    return window.localStorage.getItem(KEY) === "1";
  } catch {
    return false;
  }
}

export function PerfNotice({ className }: { className?: string }) {
  const [show, setShow] = useState(false);
  const capture = useSyncExternalStore(perfCaptureSubscribe, perfCaptureOn, () => false);
  useEffect(() => setShow(!seen()), []);
  if (!show || !capture) return null;
  const dismiss = () => {
    setShow(false);
    try {
      window.localStorage.setItem(KEY, "1");
    } catch {}
  };
  return (
    <div role="note" data-perf-notice
      className={cn("flex items-start gap-2 rounded-md border border-border bg-bg-elev-1 px-3 py-2 text-xs text-fg-dim", className)}>
      <span className="min-w-0 flex-1">{PERF_NOTICE}</span>
      <button type="button" onClick={dismiss}
        className="shrink-0 rounded border border-border px-2 py-0.5 text-fg hover:bg-bg-elev-2">
        Got it
      </button>
    </div>
  );
}
