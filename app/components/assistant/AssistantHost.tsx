"use client";

import { useEffect, useState, type ReactNode } from "react";
import { usePathname } from "next/navigation";

import { ErrorBoundary } from "@/components/ErrorBoundary";
import { lazyModule, useLazyModule } from "@/lib/lazyModule";
import { AgentBridgeProvider, createAgentBridge } from "./agentBridge";
import { AssistantSlotContext, createAssistantSlot } from "./assistantSlot";

const assistantRuntime = lazyModule(() => import("./AssistantProvider"));

function isMessagesProPath(pathname: string): boolean {
  return pathname === "/messages-pro" || pathname.startsWith("/messages-pro/");
}

export function AssistantHost({ children }: { children: ReactNode }) {
  const pathname = usePathname() ?? "/";
  const active = !isMessagesProPath(pathname);
  const [everActive, setEverActive] = useState(active);
  useEffect(() => {
    if (active && !everActive) setEverActive(true);
  }, [active, everActive]);
  const [bridge] = useState(createAgentBridge);
  const [slot] = useState(createAssistantSlot);
  const mod = useLazyModule(assistantRuntime, everActive);
  return (
    <AssistantSlotContext.Provider value={slot}>
      <AgentBridgeProvider bridge={bridge}>
        {children}
        {everActive && mod && (
          <ErrorBoundary scope="assistant" fallback={null}>
            <mod.AssistantRuntime bridge={bridge} slot={slot} />
          </ErrorBoundary>
        )}
      </AgentBridgeProvider>
    </AssistantSlotContext.Provider>
  );
}
