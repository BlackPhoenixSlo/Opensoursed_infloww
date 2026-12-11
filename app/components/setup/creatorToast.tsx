"use client";

import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { readProxies, type ProxyList } from "@/components/setup/proxyApi";
import { BRAND_NAME } from "@/lib/brand";
import { cellMode } from "@/lib/cellFlag";
import { cn } from "@/lib/utils";

const TOAST_EVENT = "creators-toast";

export function toast(text: string, tone: "ok" | "err" = "ok") {
  window.dispatchEvent(new CustomEvent(TOAST_EVENT, { detail: { text, tone } }));
}

export function CreatorToaster() {
  const [t, setT] = useState<{ text: string; tone: "ok" | "err"; n: number } | null>(null);
  useEffect(() => {
    const on = (e: Event) => setT((p) => ({ ...(e as CustomEvent).detail, n: (p?.n ?? 0) + 1 }));
    window.addEventListener(TOAST_EVENT, on);
    return () => window.removeEventListener(TOAST_EVENT, on);
  }, []);
  useEffect(() => {
    if (!t) return;
    const id = setTimeout(() => setT(null), 3000);
    return () => clearTimeout(id);
  }, [t]);
  if (!t) return null;
  return (
    <div role="status" className={cn(
      "fixed left-1/2 top-[60px] z-[60] -translate-x-1/2 rounded-lg border bg-panel px-4 py-2 text-sm shadow-lg",
      t.tone === "ok" ? "border-ok/40 text-ok" : "border-err/40 text-err",
    )}>
      {t.text}
    </div>
  );
}

export function useProxyList({ fresh, displayOnly }: { fresh?: boolean; displayOnly?: boolean } = {}) {
  return useQuery<ProxyList>({
    queryKey: displayOnly && cellMode() ? ["proxies", "list", "display"] : ["proxies", "list"],
    queryFn: () => readProxies<ProxyList>({ exclude: displayOnly }),
    staleTime: 60_000,
    refetchOnMount: fresh ? "always" : true,
  });
}

export const INFLOWWWW_PROXY = `${BRAND_NAME} proxy`;
export const NO_PROXY = "No proxy (server IP)";
export const deletedCreatorText = (name: string) => `${name} deleted`;
export const leftCreatorText = (name: string) => `${name} removed from your agency. The other agency keeps it.`;
