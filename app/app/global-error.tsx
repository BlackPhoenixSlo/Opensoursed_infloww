"use client";

import "./globals.css";
import { useEffect } from "react";

import { EmptyState } from "@/components/ui/EmptyState";
import { flushLoadedChatDrafts as flushChatDrafts } from "@/lib/chatDraftFlush";
import { reloadOnStaleChunk } from "@/lib/chunkReload";
import { reportError } from "@/lib/errorReporter";
import { reloadHeld } from "@/lib/staleTab";

export default function GlobalError({ error, reset }: { error: Error & { digest?: string }; reset: () => void }) {
  useEffect(() => {
    reportError(error, "react-render", { scope: "global" });
    reloadOnStaleChunk(error, { flush: flushChatDrafts, held: reloadHeld });
  }, [error]);
  let theme: "light" | undefined;
  try { if (localStorage.getItem("chatterly:theme") === "light") theme = "light"; } catch { /* no storage (server, blocked): dark */ }
  return (
    <html lang="en" data-theme={theme}>
      <body className="grid min-h-screen place-items-center bg-bg p-6 text-fg">
        <EmptyState kind="error" text="Something went wrong." textClassName="text-fg-dim" onRetry={reset} />
      </body>
    </html>
  );
}
