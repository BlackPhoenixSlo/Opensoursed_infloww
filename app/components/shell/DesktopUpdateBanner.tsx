"use client";

import { useEffect, useReducer, useSyncExternalStore } from "react";
import { Check, Copy, X } from "lucide-react";

import { DESKTOP_URL } from "@/lib/brand";
import { copyText } from "@/lib/clipboard";
import { parseVersion } from "@/lib/desktopVersion";
import { subscribeToStorage } from "@/lib/storageSync";
import {
  asPlatform,
  FALLBACK_INFO,
  INITIAL_UPDATE,
  needsUpdate,
  parseUpdateInfo,
  SHELL_NAME,
  updateCommand,
  updateReducer,
  VERSION_URL,
} from "./desktopUpdate";

const CLOSED_KEY = "chatterly:desktop-update-closed";
const CLOSED_EVENT = "desktop-update-banner-closed";
const subscribeClosed = subscribeToStorage(CLOSED_EVENT);

function readClosed(): string | null {
  try {
    return localStorage.getItem(CLOSED_KEY);
  } catch {
    return null;
  }
}

export function DesktopUpdateBanner() {
  const [state, dispatch] = useReducer(updateReducer, INITIAL_UPDATE);
  const closedFor = useSyncExternalStore(subscribeClosed, readClosed, () => null);
  const shell = typeof window === "undefined" ? undefined : window.fasttShell;

  useEffect(() => {
    if (!parseVersion(window.fasttShell?.version)) return;
    let live = true;
    fetch(VERSION_URL, { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : null))
      .catch(() => null)
      .then((raw) => { if (live) dispatch({ type: "loaded", info: parseUpdateInfo(raw) ?? FALLBACK_INFO }); });
    return () => { live = false; };
  }, []);

  useEffect(() => {
    if (!state.copied) return;
    const t = setTimeout(() => dispatch({ type: "copyFaded" }), 2000);
    return () => clearTimeout(t);
  }, [state.copied]);

  const { info } = state;
  if (!info || !needsUpdate(shell?.version, info, closedFor)) return null;
  const platform = asPlatform(shell?.platform);
  const command = updateCommand(info, platform, window.location.origin);

  const close = () => {
    try { localStorage.setItem(CLOSED_KEY, info.version); } catch {}
    window.dispatchEvent(new Event(CLOSED_EVENT));
  };
  const copy = () => {
    if (!command) return;
    void copyText(command).then((ok) => ok && dispatch({ type: "copied" }));
  };

  return (
    <div
      role="status"
      className="fixed bottom-[calc(0.75rem+env(safe-area-inset-bottom))] right-3 z-[60] w-[min(26rem,calc(100vw-1.5rem))] rounded-lg border border-border bg-bg-elev-1 px-3 py-2 text-sm text-fg shadow-lg"
    >
      <div className="flex items-center gap-3">
        <span className="flex-1">Desktop update available (v{info.version})</span>
        {command ? (
          <button type="button" onClick={() => dispatch({ type: "toggle" })} aria-expanded={state.open} className="text-accent underline">
            {state.open ? "Hide" : `Update to v${info.version}`}
          </button>
        ) : (
          // new window: the desktop opens a same-origin one in the app, not the OS browser
          <a href={DESKTOP_URL} target="_blank" rel="noopener" className="text-accent underline">
            Download
          </a>
        )}
        <button
          type="button"
          onClick={close}
          aria-label="Close update banner"
          className="w-6 h-6 grid place-items-center rounded text-fg-dim hover:text-fg hover:bg-bg-elev-2"
        >
          <X aria-hidden className="w-3.5 h-3.5" />
        </button>
      </div>
      {command && platform && state.open && (
        <div className="mt-2 space-y-2">
          <p className="text-fg-dim">
            Copy this line, paste it in {SHELL_NAME[platform]} and press Enter. It closes the app, installs v{info.version} and opens it again.
          </p>
          <div className="flex items-stretch gap-2">
            <code className="flex-1 select-all break-all rounded border border-border bg-bg-elev-2 px-2 py-1 font-mono text-xs">{command}</code>
            <button
              type="button"
              onClick={copy}
              className="flex items-center gap-1 rounded border border-border px-2 text-xs hover:bg-bg-elev-2"
            >
              {state.copied ? <Check aria-hidden className="w-3.5 h-3.5" /> : <Copy aria-hidden className="w-3.5 h-3.5" />}
              {state.copied ? "Copied" : "Copy"}
            </button>
          </div>
          <a href={DESKTOP_URL} target="_blank" rel="noopener" className="text-xs text-accent underline">
            Or download it from the download page
          </a>
        </div>
      )}
    </div>
  );
}
